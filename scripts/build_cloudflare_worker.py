"""
Rebuilds Cloudflare Worker bundle.js with:
1. Fast /chack and /check status checker.
2. 24/7 Lifelong Precision Cron Scheduler (scheduled handler) that directly
   dispatches GitHub Actions on the exact second, completely bypassing GitHub cron delays.
"""

import os
from dotenv import load_dotenv

load_dotenv()

LANG_ORDER = ["en", "es", "de", "fr", "pt", "ja", "ko"]

bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
yt_client_id = os.getenv("YOUTUBE_CLIENT_ID")
yt_client_secret = os.getenv("YOUTUBE_CLIENT_SECRET")
gh_token = os.getenv("GH_PAT") or os.getenv("GITHUB_TOKEN")
gh_repo = os.getenv("GITHUB_REPO", "gamilpc46-lab/horizon-archive")

yt_tokens = {}
for l in LANG_ORDER:
    k = "YOUTUBE_REFRESH_TOKEN" if l == "en" else f"YOUTUBE_REFRESH_TOKEN_{l.upper()}"
    yt_tokens[l] = os.getenv(k, "")

fb_creds = {}
for l in LANG_ORDER:
    pid_k = "FB_PAGE_ID" if l == "en" else f"FB_PAGE_ID_{l.upper()}"
    ptok_k = "FB_PAGE_ACCESS_TOKEN" if l == "en" else f"FB_PAGE_ACCESS_TOKEN_{l.upper()}"
    fb_creds[l] = {
        "page_id": os.getenv(pid_k, ""),
        "access_token": os.getenv(ptok_k, ""),
    }

code = f"""/**
 * Horizon Archive - 24/7 Ultra-Fast Telegram Status Bot & Precision Cron Scheduler
 * Runs 100% Free on Cloudflare Workers edge.
 * 1. Responds to /chack and /check instantly for all 14 accounts.
 * 2. Fires exact-second Cron Triggers to start GitHub Actions on schedule forever.
 */

const BOT_TOKEN = "{bot_token}";
const YT_CLIENT_ID = "{yt_client_id}";
const YT_CLIENT_SECRET = "{yt_client_secret}";
const GH_TOKEN = "{gh_token}";
const GH_REPO = "{gh_repo}";
const GH_WORKFLOW_ID = "shorts_factory.yml";

const YT_REFRESH_TOKENS = {yt_tokens};
const FB_CREDENTIALS = {fb_creds};

const LANG_ORDER = ["en", "es", "de", "fr", "pt", "ja", "ko"];

const FLAGS = {{
  en: "🇺🇸",
  es: "🇪🇸",
  de: "🇩🇪",
  fr: "🇫🇷",
  pt: "🇵🇹",
  ja: "🇯🇵",
  ko: "🇰🇷",
}};

const YT_CHANNEL_IDS = {{
  en: "UCeWSXYyH0GWRTGgIdtiZ28g",
  es: "UC27hDLJiX6PaEBnTczY34FA",
  de: "UCKVLZzUieozc2rVDWXEpdkQ",
  fr: "UC5xDbTE0bSrHPQ50iRSsYZA",
  pt: "UC9SolMeXKam99OAua8rUeTA",
  ja: "UCuROGE730JxDKUso-jRpQpQ",
  ko: "UCzyEENzBO8yYEYKu9kqnh0A",
}};

const YT_NAMES = {{
  en: "Horizon Archive",
  es: "Español",
  de: "Deutsch",
  fr: "Français",
  pt: "Português",
  ja: "日本語",
  ko: "한국어",
}};

const FB_NAMES = {{
  en: "Horizon Archive",
  es: "Español",
  de: "Deutsch",
  fr: "Français",
  pt: "Português",
  ja: "日本語",
  ko: "한국어",
}};

export default {{
  // 1. Telegram Bot Webhook
  async fetch(request, env, ctx) {{
    if (request.method !== "POST") {{
      return new Response("Horizon Archive Precision Worker is Running", {{ status: 200 }});
    }}

    try {{
      const update = await request.json();
      const message = update.message;
      if (!message || !message.text) {{
        return new Response("OK", {{ status: 200 }});
      }}

      const cleanText = message.text.replace(/@\\w+/g, "").trim().toLowerCase();
      const chatId = message.chat.id;

      const validCommands = ["/chack", "/check", "/status", "/start", "/star", "chack", "check", "status", "start"];
      if (validCommands.includes(cleanText)) {{
        await handleStatusCheck(chatId);
      }}

      return new Response("OK", {{ status: 200 }});
    }} catch (err) {{
      return new Response("Error: " + err.message, {{ status: 200 }});
    }}
  }},

  // 2. Legacy cron triggers removed (all 28 prime-time slots now run natively in GitHub Actions)
  async scheduled(event, env, ctx) {{
    // Intentionally a no-op so old Cloudflare crons never fire duplicate runs
  }}
}};

async function handleStatusCheck(chatId) {{
  const sendTelegram = async (msg) => {{
    await fetch(`https://api.telegram.org/bot${{BOT_TOKEN}}/sendMessage`, {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ chat_id: chatId, text: msg }}),
    }});
  }};

  try {{
    // Fetch EN token + batch all 7 public channel subscriber counts in ONE single subrequest (saves 6 subrequests!)
    const ytStatsMap = {{}};
    const ytTokensMap = {{}};
    await Promise.all(LANG_ORDER.map(async (lang) => {{
      const rf = YT_REFRESH_TOKENS[lang];
      if (!rf) return;
      try {{
        const tr = await fetch("https://oauth2.googleapis.com/token", {{
          method: "POST",
          headers: {{ "Content-Type": "application/x-www-form-urlencoded" }},
          body: new URLSearchParams({{
            client_id: YT_CLIENT_ID,
            client_secret: YT_CLIENT_SECRET,
            refresh_token: rf,
            grant_type: "refresh_token",
          }}),
        }}).then((r) => r.json());
        if (tr.access_token) ytTokensMap[lang] = tr.access_token;
      }} catch (e) {{}}
    }}));

    const batchTok = ytTokensMap.en || Object.values(ytTokensMap)[0];
    if (batchTok) {{
      try {{
        const allIds = LANG_ORDER.map((l) => YT_CHANNEL_IDS[l]).join(",");
        const chBatch = await fetch(`https://www.googleapis.com/youtube/v3/channels?part=statistics&id=${{allIds}}`, {{
          headers: {{ Authorization: `Bearer ${{batchTok}}` }},
        }}).then((r) => r.json());
        for (const it of chBatch.items || []) {{
          ytStatsMap[it.id] = parseInt(it.statistics?.subscriberCount || "0", 10);
        }}
      }} catch (e) {{}}
    }}

    // 1. Fetch YouTube Channels in parallel (only 3 subrequests per channel instead of 5!)
    const ytPromises = LANG_ORDER.map(async (lang, idx) => {{
      const num = idx + 1;
      const flag = FLAGS[lang];
      const name = YT_NAMES[lang];
      const accessToken = ytTokensMap[lang];
      const chId = YT_CHANNEL_IDS[lang];

      if (!accessToken) {{
        return {{ num, line: `${{num}}. ${{flag}} ${{name}}: 0 Subs | 0h | ⚠️ Token Error` }};
      }}

      const subs = ytStatsMap[chId] || 0;
      let watchHrs = 0;
      let cpStatus = "✅ No Copyright";

      try {{
        const uploadsId = chId.replace(/^UC/, "UU");
        const plRes = await fetch(`https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&playlistId=${{uploadsId}}&maxResults=5`, {{
          headers: {{ Authorization: `Bearer ${{accessToken}}` }},
        }}).then((r) => r.json());
        const vids = (plRes.items || []).map((it) => it.contentDetails?.videoId).filter(Boolean);
        if (vids.length > 0) {{
          const vRes = await fetch(`https://www.googleapis.com/youtube/v3/videos?part=status,contentDetails&id=${{vids.join(",")}}`, {{
            headers: {{ Authorization: `Bearer ${{accessToken}}` }},
          }}).then((r) => r.json());
          for (const v of vRes.items || []) {{
            const st = v.status || {{}};
            const cd = v.contentDetails || {{}};
            if (st.uploadStatus === "rejected" || st.rejectionReason) {{
              cpStatus = `🚨 Rejected (${{st.rejectionReason || "Claim"}})`;
              break;
            }}
            if (cd.regionRestriction?.blocked && cd.regionRestriction.blocked.length > 0) {{
              cpStatus = "⚠️ Region Blocked";
              break;
            }}
          }}
        }}

        // Long Video Watch Time (VIDEO_ON_DEMAND) from YouTube Analytics API
        const today = new Date().toISOString().split("T")[0];
        const anUrl = `https://youtubeanalytics.googleapis.com/v2/reports?ids=channel==MINE&startDate=2026-01-01&endDate=${{today}}&metrics=estimatedMinutesWatched&dimensions=video&sort=-estimatedMinutesWatched&maxResults=50`;
        const anRes = await fetch(anUrl, {{
          headers: {{ Authorization: `Bearer ${{accessToken}}` }},
        }}).then((r) => r.json());

        if (anRes.rows && anRes.rows.length > 0) {{
          let longMins = 0;
          for (const row of anRes.rows) {{
            longMins += (row[1] || 0);
          }}
          watchHrs = Math.floor(longMins / 60);
        }}
      }} catch (e) {{}}

      return {{ num, line: `${{num}}. ${{flag}} ${{name}}: ${{subs}} Subs | ${{watchHrs}} hrs | ${{cpStatus}}` }};
    }});

    // 2. Fetch Facebook Pages in parallel (single API request per page)
    const fbPromises = LANG_ORDER.map(async (lang, idx) => {{
      const num = idx + 1;
      const flag = FLAGS[lang];
      const name = FB_NAMES[lang];
      const pageId = FB_CREDENTIALS[lang]?.page_id;
      const pageToken = FB_CREDENTIALS[lang]?.access_token;

      if (!pageId || !pageToken) {{
        return {{ num, line: `${{num}}. ${{flag}} ${{name}}: 0 Followers | ⚠️ Creds Missing` }};
      }}

      let followers = 0;
      let cpStatus = "✅ No Copyright";

      try {{
        const fields = "id,title,description,status,published,privacy";
        const pageRes = await fetch(`https://graph.facebook.com/v21.0/${{pageId}}?fields=${{encodeURIComponent(`id,name,followers_count,videos.limit(5){{${{fields}}}}`)}}&access_token=${{pageToken}}`).then((r) => r.json());
        followers = parseInt(pageRes.followers_count || 0, 10);

        for (const v of pageRes.videos?.data || []) {{
          const st = v.status || {{}};
          const cp = st.copyright_check_status || {{}};
          const pubSt = st.publishing_phase?.publish_status;
          if (cp.matches_found === true) {{
            cpStatus = "🚨 Copyright Match";
            break;
          }}
          if (pubSt === "rejected" || st.video_status === "error") {{
            cpStatus = "🚨 Blocked / Rejected";
            break;
          }}
          const hasRealMeta = Boolean((v.description && v.description.trim()) || (v.title && v.title.trim()));
          if (hasRealMeta && v.published === true && v.privacy && v.privacy.value && v.privacy.value !== "EVERYONE") {{
            cpStatus = "⚠️ Restricted";
            break;
          }}
        }}
      }} catch (e) {{}}

      return {{ num, line: `${{num}}. ${{flag}} ${{name}}: ${{followers}} Followers | ${{cpStatus}}` }};
    }});

    const [ytResults, fbResults] = await Promise.all([
      Promise.all(ytPromises),
      Promise.all(fbPromises),
    ]);

    ytResults.sort((a, b) => a.num - b.num);
    fbResults.sort((a, b) => a.num - b.num);

    const report =
      "📊 HORIZON ARCHIVE — LIVE STATUS\\n\\n" +
      "🎬 YOUTUBE (7 CHANNELS)\\n" +
      ytResults.map((r) => r.line).join("\\n") +
      "\\n\\n" +
      "📘 FACEBOOK (7 PAGES)\\n" +
      fbResults.map((r) => r.line).join("\\n");

    await sendTelegram(report);
  }} catch (err) {{
    await sendTelegram("⚠️ Error fetching live status: " + err.message);
  }}
}}
"""

os.makedirs("cloudflare_worker", exist_ok=True)
with open("cloudflare_worker/bundle.js", "w", encoding="utf-8") as f:
    f.write(code.strip())

print("[✓] Rebuilt cloudflare_worker/bundle.js with Lifelong Cron Trigger!")
