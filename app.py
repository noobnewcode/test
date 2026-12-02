import os
import io
import json
import uuid
import time
import shutil
import zipfile
import asyncio
import urllib.parse
import requests
import edge_tts
import streamlit as st
from pydub import AudioSegment
from google import genai

st.set_page_config(page_title="AutoMatch Cloud Test", layout="wide")
st.title("🎬 AutoMatch Cloud — Bản Test Nhanh (Không Cần Cài Máy)")

VOICES = {
    "Tiếng Việt - NamMinh (Nam, kể chuyện)": "vi-VN-NamMinhNeural",
    "Tiếng Việt - HoaiMy (Nữ, tự nhiên)": "vi-VN-HoaiMyNeural",
    "Tiếng Anh - Andrew (Nam, documentary)": "en-US-AndrewNeural",
    "Tiếng Anh - Emma (Nữ, storytelling)": "en-US-EmmaNeural",
}

async def _tts(text: str, voice: str, rate: str, out_path: str):
    await edge_tts.Communicate(text, voice, rate=rate).save(out_path)

def make_scenes_ai(script: str, api_key: str, style: str) -> list:
    client = genai.Client(api_key=api_key)
    prompt = f"""
Chia kịch bản sau thành các phân cảnh ngắn (mỗi cảnh 1-2 câu, khoảng 4-7 giây đọc).
Phong cách hình ảnh: {style}.
Trả về JSON Array thuần túy (không markdown), mỗi phần tử gồm:
- "id": số thứ tự bắt đầu từ 1
- "text": lời thoại giữ nguyên ngôn ngữ gốc
- "image_prompt": prompt tiếng Anh chi tiết mô tả cảnh quay theo phong cách trên

Kịch bản:
{script}
"""
    res = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config={"response_mime_type": "application/json"},
    )
    return json.loads(res.text)

def gen_image(prompt: str, out_path: str, w: int, h: int):
    url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}?width={w}&height={h}&nologo=true"
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    with open(out_path, "wb") as f:
        f.write(r.content)

def build_capcut_zip(project_name: str, scenes: list, voice_path: str, w: int, h: int) -> bytes:
    tmp_dir = f"tmp_{project_name}"
    res_dir = os.path.join(tmp_dir, "Resources")
    if os.path.exists(tmp_dir):
        shutil.rmtree(tmp_dir)
    os.makedirs(res_dir, exist_ok=True)

    dst_voice = os.path.join(res_dir, "voice_full.mp3")
    shutil.copy2(voice_path, dst_voice)
    voice_id = str(uuid.uuid4()).upper()

    v_mats, v_segs, t_mats, t_segs = [], [], [], []
    total_us = 0

    for sc in scenes:
        start_us, dur_us = sc["start_us"], sc["dur_us"]
        total_us = max(total_us, start_us + dur_us)

        if os.path.exists(sc["img_path"]):
            fname = os.path.basename(sc["img_path"])
            shutil.copy2(sc["img_path"], os.path.join(res_dir, fname))
            mid = str(uuid.uuid4()).upper()
            v_mats.append({
                "id": mid, "path": f"Resources/{fname}", "type": "photo",
                "duration": dur_us, "width": w, "height": h
            })
            v_segs.append({
                "id": str(uuid.uuid4()).upper(), "material_id": mid,
                "target_timerange": {"start": start_us, "duration": dur_us},
                "source_timerange": {"start": 0, "duration": dur_us},
            })

        tid = str(uuid.uuid4()).upper()
        t_mats.append({
            "id": tid, "type": "subtitle",
            "content": json.dumps({
                "text": sc["text"],
                "styles": [{"fill": {"content": {"solid": {"color": [1.0, 1.0, 1.0]}}}, "size": 7.0}]
            }, ensure_ascii=False)
        })
        t_segs.append({
            "id": str(uuid.uuid4()).upper(), "material_id": tid,
            "target_timerange": {"start": start_us, "duration": dur_us},
            "source_timerange": {"start": 0, "duration": dur_us},
        })

    draft_content = {
        "canvas_config": {"width": w, "height": h, "ratio": "original"},
        "duration": total_us, "fps": 30.0, "id": str(uuid.uuid4()).upper(),
        "materials": {
            "videos": v_mats,
            "audios": [{"id": voice_id, "path": "Resources/voice_full.mp3", "type": "extract_music", "duration": total_us}],
            "texts": t_mats,
        },
        "tracks": [
            {"id": str(uuid.uuid4()).upper(), "type": "video", "segments": v_segs},
            {"id": str(uuid.uuid4()).upper(), "type": "audio", "segments": [{
                "id": str(uuid.uuid4()).upper(), "material_id": voice_id,
                "target_timerange": {"start": 0, "duration": total_us},
                "source_timerange": {"start": 0, "duration": total_us}, "volume": 1.0
            }]},
            {"id": str(uuid.uuid4()).upper(), "type": "text", "segments": t_segs},
        ]
    }
    now_us = int(time.time() * 1_000_000)
    draft_meta = {
        "draft_id": str(uuid.uuid4()).upper(), "draft_name": project_name,
        "tm_draft_create": now_us, "tm_draft_modified": now_us, "tm_duration": total_us
    }

    with open(os.path.join(tmp_dir, "draft_content.json"), "w", encoding="utf-8") as f:
        json.dump(draft_content, f, ensure_ascii=False, indent=2)
    with open(os.path.join(tmp_dir, "draft_meta_info.json"), "w", encoding="utf-8") as f:
        json.dump(draft_meta, f, ensure_ascii=False, indent=2)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(tmp_dir):
            for file in files:
                full = os.path.join(root, file)
                arc = os.path.join(project_name, os.path.relpath(full, tmp_dir))
                zf.write(full, arc)
    return buf.getvalue()

# GIAO DIỆN CHÍNH
with st.sidebar:
    st.header("⚙️ Cài đặt")
    gemini_key = st.text_input("Gemini API Key (Miễn phí tại aistudio.google.com):", type="password")
    project_name = st.text_input("Tên dự án:", value="Video_Test_01")
    voice_name = st.selectbox("Giọng đọc:", list(VOICES.keys()))
    rate = st.slider("Tốc độ đọc (%)", -20, 40, 5)
    aspect = st.selectbox("Khung hình:", ["9:16 (TikTok/Shorts - 720x1280)", "16:9 (YouTube - 1280x720)"])
    W, H = (720, 1280) if "9:16" in aspect else (1280, 720)
    style = st.text_input("Phong cách ảnh AI:", value="Cinematic 3D animation, dramatic lighting, 4k")

script = st.text_area(
    "Nhập kịch bản ngắn để test thử (khoảng 3–6 câu cho nhanh):",
    height=150,
    value="Bạn thức dậy và cái lạnh đã tràn vào tận nơi trú ẩn. Hơi thở của bạn đóng băng ngay trong không khí. Không có máy sưởi, không có cửa kính cách nhiệt. Vậy tổ tiên chúng ta đã sống sót qua mùa đông khắc nghiệt như thế nào?"
)

if st.button("🚀 Chạy Tự Động 1-Click", type="primary"):
    if not gemini_key:
        st.error("Vui lòng nhập Gemini API Key ở thanh bên trái.")
    elif not script.strip():
        st.warning("Vui lòng nhập kịch bản.")
    else:
        work_dir = f"work_{project_name}"
        os.makedirs(work_dir, exist_ok=True)

        with st.spinner("1/3: Gemini AI đang chia cảnh và viết prompt ảnh..."):
            scenes = make_scenes_ai(script, gemini_key, style)

        st.info(f"Đã chia thành **{len(scenes)} phân cảnh**. Đang tạo giọng đọc & ảnh AI...")
        bar = st.progress(0)
        combined_audio = AudioSegment.empty()
        rate_str = f"+{rate}%" if rate >= 0 else f"{rate}%"
        cursor_us = 0

        for idx, sc in enumerate(scenes):
            a_path = os.path.join(work_dir, f"aud_{sc['id']}.mp3")
            asyncio.run(_tts(sc["text"], VOICES[voice_name], rate_str, a_path))
            seg = AudioSegment.from_file(a_path)
            dur_us = int(len(seg) * 1000)

            sc["start_us"] = cursor_us
            sc["dur_us"] = dur_us
            cursor_us += dur_us
            combined_audio += seg

            img_path = os.path.join(work_dir, f"scene_{sc['id']:02d}.jpg")
            gen_image(sc["image_prompt"], img_path, W, H)
            sc["img_path"] = img_path
            bar.progress((idx + 1) / len(scenes))

        voice_full = os.path.join(work_dir, "voice_full.mp3")
        combined_audio.export(voice_full, format="mp3", bitrate="192k")

        st.success("Hoàn tất toàn bộ! Nghe thử giọng đọc và xem ảnh bên dưới:")
        st.audio(voice_full)

        cols = st.columns(min(4, len(scenes)))
        for idx, sc in enumerate(scenes):
            cols[idx % len(cols)].image(sc["img_path"], caption=f"Cảnh {sc['id']}: {sc['text']}")

        zip_bytes = build_capcut_zip(project_name, scenes, voice_full, W, H)
        st.download_button(
            label="📦 Tải CapCut Draft (.zip) về máy",
            data=zip_bytes,
            file_name=f"{project_name}_CapCutDraft.zip",
            mime="application/zip",
            type="primary",
        )
