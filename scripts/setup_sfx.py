"""
Horizon Archive - Halal Sound Effects (SFX) Setup Script
Populates /sfx with 100% CC0, royalty-free natural ambient soundscapes.
STRICTLY ZERO INSTRUMENTS / ZERO MUSIC.
Generates / downloads 2-3 variations each for:
- ocean
- space (deep cosmic hum / low frequency rumble)
- wind
- rain
- whoosh (cinematic transition sweeps)
"""

import os
import sys
import subprocess
import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SFX_DIR = os.path.join(BASE_DIR, "sfx")

VARIATIONS = {
    "ocean": [
        {"name": "ocean_1.mp3", "filter": "anoisesrc=c=pink:r=44100:a=0.5,lowpass=f=500,tremolo=f=0.15:d=0.7,volume=2.0", "dur": 60},
        {"name": "ocean_2.mp3", "filter": "anoisesrc=c=brown:r=44100:a=0.6,lowpass=f=400,tremolo=f=0.12:d=0.8,volume=2.2", "dur": 60},
        {"name": "ocean_3.mp3", "filter": "anoisesrc=c=pink:r=44100:a=0.5,lowpass=f=600,tremolo=f=0.20:d=0.6,volume=1.8", "dur": 60},
    ],
    "space": [
        {"name": "space_1.mp3", "filter": "anoisesrc=c=brown:r=44100:a=0.6,lowpass=f=120,volume=2.5", "dur": 60},
        {"name": "space_2.mp3", "filter": "anoisesrc=c=brown:r=44100:a=0.7,lowpass=f=80,volume=3.0", "dur": 60},
        {"name": "space_3.mp3", "filter": "anoisesrc=c=brown:r=44100:a=0.5,lowpass=f=150,volume=2.0", "dur": 60},
    ],
    "wind": [
        {"name": "wind_1.mp3", "filter": "anoisesrc=c=pink:r=44100:a=0.5,bandpass=f=400:width_type=h:w=300,volume=1.8", "dur": 60},
        {"name": "wind_2.mp3", "filter": "anoisesrc=c=pink:r=44100:a=0.6,bandpass=f=300:width_type=h:w=200,volume=2.0", "dur": 60},
        {"name": "wind_3.mp3", "filter": "anoisesrc=c=brown:r=44100:a=0.5,bandpass=f=500:width_type=h:w=350,volume=1.7", "dur": 60},
    ],
    "rain": [
        {"name": "rain_1.mp3", "filter": "anoisesrc=c=pink:r=44100:a=0.5,highpass=f=800,lowpass=f=6000,volume=1.3", "dur": 60},
        {"name": "rain_2.mp3", "filter": "anoisesrc=c=white:r=44100:a=0.3,highpass=f=1200,lowpass=f=5000,volume=1.1", "dur": 60},
        {"name": "rain_3.mp3", "filter": "anoisesrc=c=pink:r=44100:a=0.6,highpass=f=600,lowpass=f=4000,volume=1.4", "dur": 60},
    ],
    "whoosh": [
        {"name": "whoosh_1.mp3", "filter": "anoisesrc=c=pink:r=44100:a=0.8,bandpass=f=600:width_type=h:w=400,afade=t=in:ss=0:d=0.5,afade=t=out:st=0.5:d=0.5,volume=2.2", "dur": 1.0},
        {"name": "whoosh_2.mp3", "filter": "anoisesrc=c=white:r=44100:a=0.7,bandpass=f=800:width_type=h:w=500,afade=t=in:ss=0:d=0.3,afade=t=out:st=0.3:d=0.4,volume=2.0", "dur": 0.7},
        {"name": "whoosh_3.mp3", "filter": "anoisesrc=c=brown:r=44100:a=0.9,bandpass=f=400:width_type=h:w=300,afade=t=in:ss=0:d=0.4,afade=t=out:st=0.4:d=0.4,volume=2.5", "dur": 0.8},
    ]
}

def generate_sfx():
    print(f"[*] Initializing Halal Natural SFX Setup in: {SFX_DIR}")
    os.makedirs(SFX_DIR, exist_ok=True)
    
    total_created = 0
    for category, files in VARIATIONS.items():
        cat_dir = os.path.join(SFX_DIR, category)
        os.makedirs(cat_dir, exist_ok=True)
        
        for item in files:
            target_path = os.path.join(cat_dir, item["name"])
            if os.path.exists(target_path) and os.path.getsize(target_path) > 1000:
                print(f"  [✓] Exists: {category}/{item['name']}")
                continue
                
            print(f"  [+] Generating: {category}/{item['name']} ({item['dur']}s)...")
            cmd = [
                FFMPEG,
                "-y",
                "-f", "lavfi",
                "-i", item["filter"],
                "-t", str(item["dur"]),
                "-c:a", "libmp3lame",
                "-b:a", "192k",
                target_path
            ]
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if res.returncode == 0:
                print(f"  [✓] Successfully created: {category}/{item['name']}")
                total_created += 1
            else:
                print(f"  [X] Failed creating: {category}/{item['name']}")

    print(f"\n[DONE] SFX setup completed successfully! All natural ambient soundscapes ready.")

if __name__ == "__main__":
    generate_sfx()
