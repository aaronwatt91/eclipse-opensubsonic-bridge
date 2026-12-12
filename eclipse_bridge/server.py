"""OpenSubsonic bridge for Eclipse Music addons (e.g. NullBeat / Nebula)."""

import hashlib
import json
import logging
import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

from aiohttp import ClientSession, ClientTimeout, web

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("eclipse_bridge")

SUBSONIC_VERSION = "1.16.1"
SERVER_TYPE = "eclipse-opensubsonic-bridge"
SERVER_VERSION = "1.0.0"


def load_config() -> dict:
    """Load configuration from Home Assistant options.json or environment variables."""
    cfg = {
        "addon_url": os.environ.get("ECLIPSE_ADDON_URL", ""),
        "username": os.environ.get("SUBSONIC_USER", "admin"),
        "password": os.environ.get("SUBSONIC_PASSWORD", "changeme"),
        "extra_query_params": os.environ.get("ECLIPSE_EXTRA_PARAMS", ""),
        "port": int(os.environ.get("PORT", "4533")),
    }
    opt_file = os.environ.get("BRIDGE_OPTIONS_FILE", "/data/options.json")
    if os.path.isfile(opt_file):
        with open(opt_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        for key in ("addon_url", "username", "password", "extra_query_params"):
            if data.get(key) is not None:
                cfg[key] = data[key]
    return cfg


def normalize_addon_base(addon_url: str, extra_params: str) -> tuple[str, dict[str, str]]:
    """Strip /manifest.json and extract base URL plus default query parameters."""
    raw = (addon_url or "").strip()
    if not raw:
        return "", {}
    parts = urlsplit(raw)
    path = parts.path.rstrip("/")
    if path.endswith("/manifest.json"):
        path = path[: -len("/manifest.json")]
    base = urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    params = dict(parse_qsl(parts.query))
    if extra_params:
        params.update(dict(parse_qsl(extra_params.lstrip("?"))))
    return base, params


class EclipseBridge:
    """Translates OpenSubsonic API requests into Eclipse Addon HTTP calls."""

    def __init__(self, cfg: dict):
        self.base_url, self.base_params = normalize_addon_base(
            cfg.get("addon_url", ""), cfg.get("extra_query_params", "")
        )
        self.username = cfg.get("username", "admin")
        self.password = cfg.get("password", "changeme")
        self.session: ClientSession | None = None
        self.tracks: dict[str, dict] = {}
        self.albums: dict[str, dict] = {}
        self.artists: dict[str, dict] = {}
        self.artwork: dict[str, str] = {}
        self.cache_file = "/data/cache.json" if os.path.isdir("/data") else "/tmp/eclipse_bridge_cache.json"
        self._load_cache()

    def _load_cache(self) -> None:
        if os.path.isfile(self.cache_file):
            try:
                with open(self.cache_file, "r", encoding="utf-8") as f:
                    d = json.load(f)
                self.tracks = d.get("tracks", {})
                self.albums = d.get("albums", {})
                self.artists = d.get("artists", {})
                self.artwork = d.get("artwork", {})
            except Exception as e:
                log.warning("Failed to load cache: %s", e)

    def _save_cache(self) -> None:
        try:
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump({
                    "tracks": self.tracks,
                    "albums": self.albums,
                    "artists": self.artists,
                    "artwork": self.artwork,
                }, f)
        except Exception as e:
            log.warning("Failed to save cache: %s", e)

    async def start(self) -> None:
        self.session = ClientSession(timeout=ClientTimeout(total=20))
        if not self.base_url:
            log.warning("addon_url is empty! Set addon_url in the add-on Configuration tab.")
        else:
            log.info("Bridge configured for Eclipse addon base: %s", self.base_url)

    async def close(self) -> None:
        if self.session:
            await self.session.close()

    def check_auth(self, query: dict) -> bool:
        """Validate Subsonic user/password or salted MD5 token."""
        if not self.password:
            return True
        user = query.get("u", "")
        if user != self.username:
            return False
        if "p" in query:
            pw = query["p"]
            if pw.startswith("enc:"):
                pw = bytes.fromhex(pw[4:]).decode("utf-8", errors="ignore")
            return pw == self.password
        if "t" in query and "s" in query:
            expected = hashlib.md5((self.password + query["s"]).encode("utf-8")).hexdigest()
            return query["t"].lower() == expected.lower()
        return False

    def build_url(self, endpoint: str, extra: dict | None = None) -> str:
        params = dict(self.base_params)
        if extra:
            params.update(extra)
        qs = urlencode(params)
        url = f"{self.base_url}{endpoint}"
        return f"{url}?{qs}" if qs else url

    async def fetch_json(self, endpoint: str, extra: dict | None = None) -> dict:
        if not self.base_url or not self.session:
            return {}
        url = self.build_url(endpoint, extra)
        async with self.session.get(url) as resp:
            if resp.status >= 400:
                log.warning("Eclipse addon %s returned HTTP %s", endpoint, resp.status)
                return {}
            return await resp.json(content_type=None)

    def _cache_track(self, t: dict) -> dict:
        tid = str(t.get("id", ""))
        if not tid:
            return {}
        title = t.get("title") or "Unknown Track"
        artist = t.get("artist") or "Unknown Artist"
        album = t.get("album") or "Single"
        art = t.get("artworkURL") or t.get("artwork") or ""
        if art:
            self.artwork[tid] = art
        fmt = (t.get("format") or "flac").lower()
        suffix = "m4a" if fmt in ("aac", "alac", "mp4", "fmp4") else fmt
        song = {
            "id": tid,
            "isDir": False,
            "title": title,
            "album": album,
            "artist": artist,
            "track": t.get("trackNumber") or 1,
            "duration": int(t.get("duration") or 0),
            "coverArt": tid if art else None,
            "suffix": suffix,
            "contentType": f"audio/{suffix}",
            "type": "music",
            "isVideo": False,
        }
        if t.get("albumId"):
            song["parent"] = str(t["albumId"])
            song["albumId"] = str(t["albumId"])
        if t.get("artistId"):
            song["artistId"] = str(t["artistId"])
        if t.get("isrc"):
            song["isrc"] = [t["isrc"]]
        song = {k: v for k, v in song.items() if v is not None}
        self.tracks[tid] = song
        return song

    def _cache_album(self, a: dict) -> dict:
        aid = str(a.get("id", ""))
        if not aid:
            return {}
        art = a.get("artworkURL") or a.get("artwork") or ""
        if art:
            self.artwork[f"alb_{aid}"] = art
        album = {
            "id": aid,
            "name": a.get("title") or a.get("name") or "Unknown Album",
            "artist": a.get("artist") or "Unknown Artist",
            "coverArt": f"alb_{aid}" if art else None,
            "songCount": int(a.get("trackCount") or len(a.get("tracks") or []) or 1),
            "duration": int(a.get("duration") or 0),
            "created": "2026-01-01T00:00:00Z",
        }
        if a.get("year"):
            album["year"] = int(a["year"])
        album = {k: v for k, v in album.items() if v is not None}
        self.albums[aid] = album
        return album

    def _cache_artist(self, ar: dict) -> dict:
        arid = str(ar.get("id", ""))
        if not arid:
            return {}
        art = ar.get("artworkURL") or ar.get("artwork") or ""
        if art:
            self.artwork[f"art_{arid}"] = art
        artist = {
            "id": arid,
            "name": ar.get("name") or "Unknown Artist",
            "coverArt": f"art_{arid}" if art else None,
            "albumCount": int(ar.get("albumCount") or len(ar.get("albums") or []) or 1),
        }
        artist = {k: v for k, v in artist.items() if v is not None}
        self.artists[arid] = artist
        return artist


def subsonic_response(params: dict, body: dict, status: str = "ok") -> web.Response:
    """Format response as Subsonic JSON or XML based on ?f= parameter."""
    fmt = params.get("f", "xml").lower()
    payload = {
        "status": status,
        "version": SUBSONIC_VERSION,
        "type": SERVER_TYPE,
        "serverVersion": SERVER_VERSION,
        "openSubsonic": True,
        **body,
    }
    if fmt == "json":
        return web.json_response({"subsonic-response": payload})

    root = ET.Element("subsonic-response", {
        "xmlns": "http://subsonic.org/restapi",
        "status": status,
        "version": SUBSONIC_VERSION,
        "type": SERVER_TYPE,
        "serverVersion": SERVER_VERSION,
        "openSubsonic": "true",
    })

    def dict_to_xml(parent: ET.Element, key: str, val):
        if isinstance(val, list):
            for item in val:
                dict_to_xml(parent, key, item)
        elif isinstance(val, dict):
            elem = ET.SubElement(parent, key)
            for k, v in val.items():
                if isinstance(v, (dict, list)):
                    dict_to_xml(elem, k, v)
                else:
                    elem.set(k, str(v).lower() if isinstance(v, bool) else str(v))
        else:
            elem = ET.SubElement(parent, key)
            elem.text = str(val)

    for k, v in body.items():
        dict_to_xml(root, k, v)

    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return web.Response(body=xml_bytes, content_type="application/xml")


def subsonic_error(params: dict, code: int, message: str) -> web.Response:
    return subsonic_response(params, {"error": {"code": code, "message": message}}, status="failed")


def make_app(bridge: EclipseBridge) -> web.Application:
    app = web.Application()

    async def handle_rest(request: web.Request) -> web.StreamResponse:
        action = request.match_info["action"].removesuffix(".view")
        params = dict(request.query)
        if request.method == "POST":
            try:
                post_data = await request.post()
                params.update({k: str(v) for k, v in post_data.items()})
            except Exception:
                pass
        if not bridge.check_auth(params):
            return subsonic_error(params, 40, "Wrong username or password.")

        if action == "ping":
            return subsonic_response(params, {})

        if action == "getLicense":
            return subsonic_response(params, {"license": {"valid": True}})

        if action == "getOpenSubsonicExtensions":
            return subsonic_response(params, {"openSubsonicExtensions": []})

        if action == "getUser":
            uname = params.get("username") or bridge.username
            return subsonic_response(params, {
                "user": {
                    "username": uname,
                    "scrobblingEnabled": False,
                    "adminRole": True,
                    "settingsRole": True,
                    "downloadRole": True,
                    "uploadRole": False,
                    "playlistRole": True,
                    "coverArtRole": True,
                    "commentRole": False,
                    "podcastRole": False,
                    "streamRole": True,
                    "jukeboxRole": False,
                    "shareRole": False,
                    "folder": [1],
                }
            })

        if action == "getScanStatus":
            return subsonic_response(params, {"scanStatus": {"scanning": False, "count": len(bridge.tracks)}})

        if action == "getGenres":
            return subsonic_response(params, {"genres": {"genre": []}})

        if action in ("getStarred", "getStarred2"):
            key = "starred2" if action == "getStarred2" else "starred"
            return subsonic_response(params, {key: {"artist": [], "album": [], "song": []}})

        if action in ("getPodcasts", "getInternetRadioStations", "getBookmarks"):
            return subsonic_response(params, {})

        if action == "getLyrics":
            return subsonic_response(params, {"lyrics": {"value": ""}})

        if action == "getLyricsBySongId":
            return subsonic_response(params, {"lyricsList": {"structuredLyrics": []}})

        if action in ("getSimilarSongs", "getSimilarSongs2"):
            key = "similarSongs2" if action == "getSimilarSongs2" else "similarSongs"
            return subsonic_response(params, {key: {"song": []}})

        if action == "getTopSongs":
            return subsonic_response(params, {"topSongs": {"song": []}})

        if action == "getArtistInfo2":
            return subsonic_response(params, {"artistInfo2": {}})

        if action == "getAlbumInfo2":
            return subsonic_response(params, {"albumInfo": {}})

        if action == "getMusicFolders":
            return subsonic_response(
                params, {"musicFolders": {"musicFolder": [{"id": 1, "name": "Eclipse"}]}}
            )

        if action in ("getIndexes", "getArtists"):
            artists = list(bridge.artists.values())
            if action == "getIndexes":
                return subsonic_response(params, {"indexes": {"lastModified": 0, "index": []}})
            return subsonic_response(
                params, {"artists": {"index": [{"name": "A-Z", "artist": artists}] if artists else []}}
            )

        if action in ("getAlbumList", "getAlbumList2"):
            key = "albumList2" if action == "getAlbumList2" else "albumList"
            return subsonic_response(params, {key: {"album": list(bridge.albums.values())[:50]}})

        if action in ("getPlaylists", "getPlaylist"):
            if action == "getPlaylists":
                return subsonic_response(params, {"playlists": {"playlist": []}})
            return subsonic_error(params, 70, "Playlist not found")

        if action in ("search3", "search2"):
            q = (params.get("query") or "").strip().strip('"')
            if not q:
                key = "searchResult3" if action == "search3" else "searchResult2"
                return subsonic_response(params, {key: {"artist": [], "album": [], "song": []}})
            data = await bridge.fetch_json("/search", {"q": q})
            songs = [s for t in data.get("tracks", []) if (s := bridge._cache_track(t))]
            albums = [a for al in data.get("albums", []) if (a := bridge._cache_album(al))]
            artists = [ar for a in data.get("artists", []) if (ar := bridge._cache_artist(a))]
            key = "searchResult3" if action == "search3" else "searchResult2"
            bridge._save_cache()
            return subsonic_response(params, {key: {"artist": artists, "album": albums, "song": songs}})

        if action == "getSong":
            sid = params.get("id", "")
            song = bridge.tracks.get(sid)
            if not song:
                stream_info = await bridge.fetch_json(f"/stream/{sid}")
                if stream_info.get("url"):
                    fmt = (stream_info.get("format") or stream_info.get("codec") or "flac").lower()
                    suffix = "m4a" if fmt in ("aac", "alac", "mp4", "fmp4") else fmt
                    song = {
                        "id": sid,
                        "isDir": False,
                        "title": f"Track {sid}",
                        "album": "Eclipse",
                        "artist": "Eclipse",
                        "track": 1,
                        "duration": 0,
                        "suffix": suffix,
                        "contentType": f"audio/{suffix}",
                        "type": "music",
                        "isVideo": False,
                    }
                    bridge.tracks[sid] = song
                else:
                    return subsonic_error(params, 70, "Song not found")
            return subsonic_response(params, {"song": song})

        if action == "getAlbum":
            aid = params.get("id", "")
            data = await bridge.fetch_json(f"/album/{aid}")
            album = bridge._cache_album(data) if data else bridge.albums.get(aid)
            if not album:
                return subsonic_error(params, 70, "Album not found")
            songs = [s for t in (data.get("tracks") or []) if (s := bridge._cache_track(t))]
            bridge._save_cache()
            return subsonic_response(params, {"album": {**album, "song": songs}})

        if action == "getArtist":
            arid = params.get("id", "")
            data = await bridge.fetch_json(f"/artist/{arid}")
            artist = bridge._cache_artist(data) if data else bridge.artists.get(arid)
            if not artist:
                return subsonic_error(params, 70, "Artist not found")
            albums = [a for al in (data.get("albums") or []) if (a := bridge._cache_album(al))]
            for t in data.get("topTracks") or []:
                bridge._cache_track(t)
            return subsonic_response(params, {"artist": {**artist, "album": albums}})

        if action == "getCoverArt":
            cid = params.get("id", "")
            art_url = bridge.artwork.get(cid)
            if not art_url or not bridge.session:
                raise web.HTTPNotFound()
            async with bridge.session.get(art_url) as resp:
                if resp.status >= 400:
                    raise web.HTTPNotFound()
                body = await resp.read()
                return web.Response(body=body, content_type=resp.content_type or "image/jpeg")

        if action in ("stream", "download"):
            tid = params.get("id", "")
            stream_info = await bridge.fetch_json(f"/stream/{tid}")
            stream_url = stream_info.get("url")
            if not stream_url or not bridge.session:
                return subsonic_error(params, 70, "Stream URL unavailable")

            req_headers = {}
            if "Range" in request.headers:
                req_headers["Range"] = request.headers["Range"]
            if isinstance(stream_info.get("headers"), dict):
                req_headers.update(stream_info["headers"])

            async with bridge.session.get(stream_url, headers=req_headers) as upstream:
                resp_headers = {}
                for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    if h in upstream.headers:
                        resp_headers[h] = upstream.headers[h]
                fmt = (stream_info.get("format") or stream_info.get("codec") or "").lower()
                if fmt and resp_headers.get("Content-Type", "").startswith("application/octet-stream"):
                    resp_headers["Content-Type"] = f"audio/{'mp4' if fmt in ('aac', 'alac', 'm4a') else fmt}"
                out = web.StreamResponse(status=upstream.status, headers=resp_headers)
                await out.prepare(request)
                async for chunk in upstream.content.iter_chunked(65536):
                    await out.write(chunk)
                await out.write_eof()
                return out

        if action == "scrobble":
            return subsonic_response(params, {})

        return subsonic_error(params, 0, f"Unsupported action: {action}")

    app.router.add_get("/rest/{action}", handle_rest)
    app.router.add_post("/rest/{action}", handle_rest)

    async def on_startup(_app):
        await bridge.start()

    async def on_cleanup(_app):
        await bridge.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    config = load_config()
    bridge_instance = EclipseBridge(config)
    web.run_app(make_app(bridge_instance), host="0.0.0.0", port=config["port"])
