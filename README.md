# Eclipse OpenSubsonic Bridge (Home Assistant Add-on)

Bridges any [Eclipse Music](https://eclipsemusic.app/docs) addon (such as **NullBeat** or **Nebula**) to **Music Assistant** via the **OpenSubsonic** API.

## Installation on Home Assistant
1. Push this `eclipse-opensubsonic-bridge` folder to a GitHub repository (or copy it into `/addons/eclipse-opensubsonic-bridge` on your Home Assistant Green).
2. In Home Assistant, go to **Settings → Add-ons → Add-on Store** → **⋮ → Repositories** (if using GitHub) or **Check for updates** (if using local `/addons`), then install **Eclipse OpenSubsonic Bridge**.
3. In the add-on's **Configuration** tab, set:
   - `addon_url`: Your NullBeat / Eclipse addon URL (e.g. `https://.../manifest.json`)
   - `username` / `password`: Credentials for Music Assistant to connect with
4. Start the add-on (listens on port `4533`).
5. In **Music Assistant → Settings → Music Providers → Add → Subsonic / OpenSubsonic**:
   - **URL:** `http://homeassistant.local:4533` (or `http://192.168.86.38:4533`)
   - **Username / Password:** Same values from step 3.
