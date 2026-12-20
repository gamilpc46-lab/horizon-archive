/**
 * Horizon Archive - Autonomous Cloudflare Worker Cron Trigger & Supabase Keep-Alive
 * 100% Free 24/7 Scheduler on Cloudflare Workers Free Tier.
 */

export default {
  // Cron Triggers (Bangladesh Time BST: 1 PM and 7 PM)
  async scheduled(event, env, ctx) {
    console.log(`[Cron Triggered] Scheduled time: ${event.scheduledTime}`);

    // 1. Supabase Keep-Alive Ping (Ensures free project never pauses after 7 days)
    if (env.SUPABASE_URL && env.SUPABASE_ANON_KEY) {
      try {
        const pingUrl = `${env.SUPABASE_URL}/rest/v1/dashboard_settings?select=id&limit=1`;
        const pingRes = await fetch(pingUrl, {
          headers: {
            "apikey": env.SUPABASE_ANON_KEY,
            "Authorization": `Bearer ${env.SUPABASE_ANON_KEY}`
          }
        });
        console.log(`[Supabase Keep-Alive] Status: ${pingRes.status}`);
      } catch (err) {
        console.error(`[Supabase Keep-Alive Error]: ${err}`);
      }
    }

    // 2. Check if System is in Active or Paused State from Supabase
    let isPaused = false;
    let masterMode = "review";
    let shortsEnabled = true;
    let longEnabled = true;

    try {
      const settingsUrl = `${env.SUPABASE_URL}/rest/v1/dashboard_settings?id=eq.1&select=*`;
      const settingsRes = await fetch(settingsUrl, {
        headers: {
          "apikey": env.SUPABASE_ANON_KEY,
          "Authorization": `Bearer ${env.SUPABASE_ANON_KEY}`
        }
      });
      if (settingsRes.ok) {
        const data = await settingsRes.json();
        if (data && data.length > 0) {
          isPaused = data[0].is_paused || false;
          masterMode = data[0].master_mode || "review";
          shortsEnabled = data[0].shorts_engine_enabled;
          longEnabled = data[0].long_engine_enabled;
        }
      }
    } catch (e) {
      console.warn("Could not fetch remote settings, using defaults.");
    }

    if (isPaused) {
      console.log("[Notice] Automation is currently paused from Dashboard. Skipping run.");
      return;
    }

    // Determine exact mode & region matching 1.5h pre-build slots (UTC)
    const now = new Date();
    const utcHours = now.getUTCHours();
    const utcDay = now.getUTCDay(); // 0=Sun,1=Mon,2=Tue,3=Wed,4=Thu,5=Fri,6=Sat
    let videoMode = "short";
    let videoRegion = "all";

    if (utcHours >= 7 && utcHours <= 9) {
      videoMode = shortsEnabled ? "short" : "short";
      videoRegion = "asia";
    } else if (utcHours >= 14 && utcHours <= 16) {
      videoMode = shortsEnabled ? "short" : "short";
      videoRegion = "west";
    } else if (utcHours >= 18 && utcHours <= 20) {
      videoRegion = "all";
      if (longEnabled && (utcDay === 1 || utcDay === 3)) {
        videoMode = "medium";
      } else if (longEnabled && utcDay === 5) {
        videoMode = "deep_dive";
      } else {
        videoMode = "short";
      }
    }

    // 3. Dispatch GitHub Actions Workflow Factory
    if (env.GITHUB_TOKEN && env.GITHUB_REPO) {
      const ghUrl = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/generate_video.yml/dispatches`;
      const ghRes = await fetch(ghUrl, {
        method: "POST",
        headers: {
          "Authorization": `token ${env.GITHUB_TOKEN}`,
          "Accept": "application/vnd.github.v3+json",
          "User-Agent": "HorizonArchive-CloudWorker"
        },
        body: JSON.stringify({
          ref: "main",
          inputs: {
            mode: videoMode,
            region: videoRegion
          }
        })
      });
      console.log(`[GitHub Actions Dispatched] Mode: ${videoMode}, Region: ${videoRegion}, Status: ${ghRes.status}`);
    }
  },

  // HTTP API for Health Check and Manual Triggering
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (url.pathname === "/" || url.pathname === "/health") {
      return new Response(JSON.stringify({
        status: "healthy",
        system: "Horizon Archive Cloud Worker",
        uptime: "24/7 Free Cloud"
      }), {
        headers: { "Content-Type": "application/json" }
      });
    }

    if (url.pathname === "/trigger" && request.method === "POST") {
      const body = await request.json().catch(() => ({}));
      const mode = body.mode || "short";

      if (env.GITHUB_TOKEN && env.GITHUB_REPO) {
        const ghUrl = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/generate_video.yml/dispatches`;
        const ghRes = await fetch(ghUrl, {
          method: "POST",
          headers: {
            "Authorization": `token ${env.GITHUB_TOKEN}`,
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "HorizonArchive-CloudWorker"
          },
          body: JSON.stringify({
            ref: "main",
            inputs: {
              mode: mode,
              topic: body.topic || ""
            }
          })
        });

        return new Response(JSON.stringify({
          success: ghRes.status === 204,
          mode: mode,
          dispatched: true
        }), {
          headers: { "Content-Type": "application/json" }
        });
      }
    }

    return new Response("Horizon Archive Cloud Worker Active", { status: 200 });
  }
};
