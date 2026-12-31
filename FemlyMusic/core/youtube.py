# Copyright (c) 2025 HrFemly
# Licensed under the MIT License.
# This file is part of FemlyMusicBot


import os
import re
import shutil
import yt_dlp
import random
import asyncio
import aiohttp
from pathlib import Path

from py_yt import Playlist, VideosSearch

from FemlyMusic import logger
from FemlyMusic.helpers import Track, utils


class DummyLogger:
    def debug(self, msg):
        pass

    def warning(self, msg):
        logger.warning("[yt-dlp] %s", msg)

    def error(self, msg):
        logger.error("[yt-dlp] %s", msg)


class YouTube:
    def __init__(self):
        self.base = "https://www.youtube.com/watch?v="
        self.cookies = []
        self.checked = False
        self.cookie_dir = "FemlyMusic/cookies"
        self.warned = False
        self.has_aria2 = shutil.which("aria2c") is not None
        self.regex = re.compile(
            r"(https?://)?(www\.|m\.|music\.)?"
            r"(youtube\.com/(watch\?v=|shorts/|playlist\?list=)|youtu\.be/)"
            r"([A-Za-z0-9_-]{11}|PL[A-Za-z0-9_-]+)([&?][^\s]*)?"
        )
        self.iregex = re.compile(
            r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)"
            r"(?!/(watch\?v=[A-Za-z0-9_-]{11}|shorts/[A-Za-z0-9_-]{11}"
            r"|playlist\?list=PL[A-Za-z0-9_-]+|[A-Za-z0-9_-]{11}))\S*"
        )

    def get_cookies(self):
        if not self.checked:
            self.cookies = []
            if os.path.isdir(self.cookie_dir):
                for file in os.listdir(self.cookie_dir):
                    if file.endswith(".txt"):
                        self.cookies.append(f"{self.cookie_dir}/{file}")
            self.checked = True
        if not self.cookies:
            if not self.warned:
                self.warned = True
                logger.warning("Cookies are missing; downloads might fail.")
            return None
        return random.choice(self.cookies)

    async def save_cookies(self, urls: list[str]) -> None:
        logger.info("Saving cookies from urls...")
        os.makedirs(self.cookie_dir, exist_ok=True)
        async with aiohttp.ClientSession() as session:
            for url in urls:
                name = url.split("/")[-1]
                link = "https://batbin.me/raw/" + name
                async with session.get(link) as resp:
                    resp.raise_for_status()
                    with open(f"{self.cookie_dir}/{name}.txt", "wb") as fw:
                        fw.write(await resp.read())
        self.checked = False
        logger.info(f"Cookies saved in {self.cookie_dir}.")

    def valid(self, url: str) -> bool:
        return bool(re.match(self.regex, url))

    def invalid(self, url: str) -> bool:
        return bool(re.match(self.iregex, url))

    async def search(self, query: str, m_id: int, video: bool = False) -> Track | None:
        try:
            _search = VideosSearch(query, limit=1, with_live=False)
            results = await _search.next()
        except Exception:
            return None
        if results and results["result"]:
            data = results["result"][0]
            duration = data.get("duration")
            return Track(
                id=data.get("id"),
                channel_name=data.get("channel", {}).get("name"),
                duration=duration,
                duration_sec=utils.to_seconds(duration) if duration else 0,
                message_id=m_id,
                title=data.get("title", "")[:25],
                thumbnail=data.get("thumbnails", [{}])[-1].get("url", "").split("?")[0],
                url=data.get("link"),
                view_count=data.get("viewCount", {}).get("short"),
                video=video,
            )
        return None

    async def playlist(self, limit: int, user: str, url: str, video: bool) -> list[Track | None]:
        tracks = []
        try:
            plist = await Playlist.get(url)
            for data in plist["videos"][:limit]:
                duration = data.get("duration")
                track = Track(
                    id=data.get("id"),
                    channel_name=data.get("channel", {}).get("name", ""),
                    duration=duration,
                    duration_sec=utils.to_seconds(duration) if duration else 0,
                    title=data.get("title", "")[:25],
                    thumbnail=data.get("thumbnails", [{}])[-1].get("url", "").split("?")[0],
                    url=data.get("link", "").split("&list=")[0],
                    user=user,
                    view_count="",
                    video=video,
                )
                tracks.append(track)
        except Exception:
            pass
        return tracks

    async def download(self, video_id: str, video: bool = False) -> str | None:
        os.makedirs("downloads", exist_ok=True)
        url = self.base + video_id

        check_exts = ["mp4"] if video else ["m4a", "webm", "opus", "mp3"]
        for ext in check_exts:
            cached = f"downloads/{video_id}.{ext}"
            if Path(cached).exists():
                return cached

        cookie = self.get_cookies()
        fmt = (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720]/best"
            if video
            else "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best"
        )

        ydl_opts = {
            "outtmpl": "downloads/%(id)s.%(ext)s",
            "quiet": True,
            "noplaylist": True,
            "geo_bypass": True,
            "no_warnings": True,
            "overwrites": False,
            "cachedir": False,
            "concurrent_fragment_downloads": 4,
            "http_chunk_size": 10485760,
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 15,
            "logger": DummyLogger(),
            "nocheckcertificate": True,
            "cookiefile": cookie,
            "format": fmt,
            "remote_components": ["ejs:github"],
        }

        if video:
            ydl_opts["merge_output_format"] = "mp4"

        if self.has_aria2:
            ydl_opts["external_downloader"] = "aria2c"
            ydl_opts["external_downloader_args"] = [
                "-x", "16",
                "-s", "16",
                "-k", "1M",
                "--quiet=true",
            ]

        def _download():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                try:
                    info = ydl.extract_info(url, download=True)
                    path = ydl.prepare_filename(info)
                    if video and not path.endswith(".mp4"):
                        mp4_path = str(Path(path).with_suffix(".mp4"))
                        if Path(mp4_path).exists():
                            return mp4_path
                    return path
                except (yt_dlp.utils.DownloadError, yt_dlp.utils.ExtractorError) as ex:
                    logger.warning("yt-dlp error for %s: %s", video_id, ex)
                    return None
                except Exception as ex:
                    logger.warning("Download failed for %s: %s", video_id, ex)
                    return None

        return await asyncio.to_thread(_download)
