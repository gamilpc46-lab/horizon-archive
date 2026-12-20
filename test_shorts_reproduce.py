import subprocess
import os
from engine.config import FFMPEG_EXE, FONT_PATH

clips = [f"K:/all project/horizon/temp/rendered_scene_{i}.mp4" for i in range(1, 8)]

concat_txt = "temp/video_concat_shorts.txt"
with open(concat_txt, "w") as f:
    for c in clips:
        f.write(f"file '{c}'\n")

audio_path = "temp/saturns-hexagon-storm_mixed_audio.aac"
ass_path = "temp/saturns-hexagon-storm_subtitles.ass"

rel_font = os.path.relpath(str(FONT_PATH)).replace("\\", "/")
rel_ass = os.path.relpath(str(ass_path)).replace("\\", "/")

filters = []
filters.append(
    f"drawtext=text='Horizon Archive':fontfile='{rel_font}':"
    f"fontsize=28:fontcolor=white@0.60:x=40:y=60:"
    f"shadowcolor=black@0.4:shadowx=2:shadowy=2"
)
filters.append(
    f"drawtext=text='Search Horizon Archive on YouTube':"
    f"fontfile='{rel_font}':fontsize=36:fontcolor=white:"
    f"box=1:boxcolor=black@0.80:boxborderw=18:x=(w-text_w)/2:y=h-480:"
    f"enable='gte(t,45.0)'"
)
filters.append(f"ass='{rel_ass}'")
filter_chain = ",".join(filters)

cmd = [
    FFMPEG_EXE, "-y",
    "-f", "concat",
    "-safe", "0",
    "-i", concat_txt,
    "-i", audio_path,
    "-vf", filter_chain,
    "-c:v", "libx264",
    "-preset", "fast",
    "-crf", "20",
    "-pix_fmt", "yuv420p",
    "-c:a", "copy",
    "-t", "5",
    "temp/test_shorts_burn.mp4"
]

print("Running command...")
res = subprocess.run(cmd, capture_output=True, text=True)
print("Return code:", res.returncode)
if res.returncode != 0:
    print("STDERR:\n", res.stderr)
else:
    print("SUCCESS! Output size:", os.path.getsize("temp/test_shorts_burn.mp4"))
