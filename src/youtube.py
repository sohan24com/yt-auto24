import json
import time
import re
import httplib2
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from .common import cfg
from .google_auth import comment_creds, creds

_yt = _an = _yt_comments = None
READ_RETRY_ATTEMPTS = 4
READ_RETRY_BASE_SECONDS = 1
_CONNECTION_ERRORS = (BrokenPipeError, ConnectionError, TimeoutError, OSError, httplib2.HttpLib2Error)


def yt():
    global _yt
    if _yt is None:
        _yt = build("youtube", "v3", credentials=creds(), cache_discovery=False)
    return _yt


def refresh_yt_client():
    """Discard a possibly stale HTTP connection pool and build a fresh YouTube client."""
    global _yt
    _yt = None
    return yt()


def _execute_readonly(request_factory):
    """Execute a read-only request with bounded connection retries and fresh transports."""
    for attempt in range(READ_RETRY_ATTEMPTS):
        try:
            return request_factory().execute()
        except _CONNECTION_ERRORS as exc:
            if attempt + 1 >= READ_RETRY_ATTEMPTS:
                raise
            delay = READ_RETRY_BASE_SECONDS * (2 ** attempt)
            print(f"YouTube read request connection error ({type(exc).__name__}); "
                  f"retry {attempt + 1}/{READ_RETRY_ATTEMPTS - 1} after {delay}s")
            refresh_yt_client()
            time.sleep(delay)


def analytics_api():
    global _an
    if _an is None:
        _an = build("youtubeAnalytics", "v2", credentials=creds(), cache_discovery=False)
    return _an


def comments_api():
    global _yt_comments
    if _yt_comments is None:
        _yt_comments = build("youtube", "v3", credentials=comment_creds(), cache_discovery=False)
    return _yt_comments


def find_upload_by_tag(tag):
    """Find a prior upload in the channel's Uploads playlist before retrying an insert.

    The tag is private video metadata rather than visible description text. Search
    stops once playlist entries are older than the YYYYMMDD date embedded in tag.
    """
    match = re.search(r"yt-auto24-id-(\d{8})-", str(tag))
    if not match:
        raise ValueError("idempotency tag must contain a YYYYMMDD date")
    target_day = match.group(1)
    channel = _execute_readonly(
        lambda: yt().channels().list(part="contentDetails", mine=True, maxResults=1))
    items = channel.get("items", [])
    if not items:
        raise RuntimeError("could not resolve the authorized channel uploads playlist")
    playlist_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    token = None
    while True:
        page = _execute_readonly(lambda: yt().playlistItems().list(
            part="snippet,contentDetails", playlistId=playlist_id, maxResults=50,
            pageToken=token,
        ))
        video_ids, older_than_target = [], False
        for item in page.get("items", []):
            published = str(item.get("snippet", {}).get("publishedAt", ""))
            day = published[:10].replace("-", "")
            if day and day < target_day:
                older_than_target = True
                continue
            video_id = item.get("contentDetails", {}).get("videoId")
            if video_id:
                video_ids.append(video_id)
        for start in range(0, len(video_ids), 50):
            ids = ",".join(video_ids[start:start + 50])
            result = _execute_readonly(lambda: yt().videos().list(part="snippet", id=ids))
            for video in result.get("items", []):
                if tag in video.get("snippet", {}).get("tags", []):
                    return video["id"]
        if older_than_target or not page.get("nextPageToken"):
            return None
        token = page["nextPageToken"]


def upload(path, title, description, tags, thumb=None, idempotency_tag=None, category_id=None):
    c = cfg()["youtube"]
    status = {"privacyStatus": c["privacy"], "selfDeclaredMadeForKids": False}
    if c.get("synthetic_disclosure"):
        status["containsSyntheticMedia"] = True
    tags = list(tags or [])
    if idempotency_tag:
        tags = list(dict.fromkeys(tags + [idempotency_tag]))
    body = {"snippet": {"title": title[:100], "description": description[:4900], "tags": tags,
                        "categoryId": str(category_id or c["category_id"]), "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": status}
    media = MediaFileUpload(str(path), chunksize=16 << 20, resumable=True, mimetype="video/mp4")
    req = yt().videos().insert(part="snippet,status", body=body, media_body=media)
    resp, fails, recovered_video_id = None, 0, None

    def check_upload_before_retry():
        nonlocal fails, recovered_video_id
        if fails >= 6 or not idempotency_tag:
            return False
        # An insert may have succeeded even if the connection broke before its
        # response arrived. Never retry it until the private tag is checked.
        recovered_video_id = find_upload_by_tag(idempotency_tag)
        if recovered_video_id:
            return True
        fails += 1
        time.sleep(5 * fails)
        return True

    while resp is None and recovered_video_id is None:
        try:
            _, resp = req.next_chunk()
        except HttpError as e:
            if e.resp.status not in (500, 502, 503, 504) or not check_upload_before_retry():
                raise
        except _CONNECTION_ERRORS:
            if not check_upload_before_retry():
                raise
    vid = recovered_video_id or resp["id"]
    if thumb:
        set_thumbnail(vid, thumb)
    return vid


def set_thumbnail(vid, path):
    try:
        yt().thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(path))).execute()
        return True
    except HttpError as e:
        print("thumbnail failed (channel must be verified):", e)
        return False


def update_title(vid, title):
    v = yt().videos().list(part="snippet", id=vid).execute()["items"][0]["snippet"]
    v["title"] = title[:100]
    yt().videos().update(part="snippet", body={"id": vid, "snippet": v}).execute()


def stats(ids):
    out = {}
    for i in range(0, len(ids), 50):
        r = yt().videos().list(part="statistics", id=",".join(ids[i:i + 50])).execute()
        for it in r.get("items", []):
            out[it["id"]] = {k: int(v) for k, v in it["statistics"].items()}
    return out


def video_report(vid, start, end):
    """Views, avg view %, thumbnail CTR (when the channel exposes it)."""
    base = "views,averageViewPercentage,averageViewDuration"
    for metrics in (base + ",videoThumbnailImpressions,videoThumbnailImpressionsClickRate", base):
        try:
            r = analytics_api().reports().query(ids="channel==MINE", startDate=start, endDate=end,
                                                metrics=metrics, filters=f"video=={vid}").execute()
            row = (r.get("rows") or [[]])[0]
            names = [h["name"] for h in r["columnHeaders"]]
            return dict(zip(names, row))
        except HttpError:
            continue
    return {}


def retention_curve(vid, start, end):
    try:
        r = analytics_api().reports().query(ids="channel==MINE", startDate=start, endDate=end,
                                            metrics="audienceWatchRatio", dimensions="elapsedVideoTimeRatio",
                                            filters=f"video=={vid}").execute()
        return [(row[0], row[1]) for row in r.get("rows", [])]
    except HttpError:
        return []


def add_comment(vid, text):
    """Post a top-level full-video CTA comment. The Data API cannot pin comments."""
    body = {"snippet": {"videoId": vid,
                        "topLevelComment": {"snippet": {"textOriginal": text[:10000]}}}}
    return comments_api().commentThreads().insert(part="snippet", body=body).execute()


def localize(vid, localizations):
    """Add translated titles/descriptions; YouTube shows each viewer the one for their language."""
    yt().videos().update(part="localizations", body={"id": vid, "localizations": localizations}).execute()



def upload_captions(video_id, srt_path, language="en", name="English"):
    """Attach an English caption track. Needs the youtube.force-ssl scope; failure is never fatal."""
    try:
        media = MediaFileUpload(str(srt_path), mimetype="application/octet-stream", resumable=False)
        comments_api().captions().insert(      # this client asks for the youtube.force-ssl scope
            part="snippet",
            body={"snippet": {"videoId": video_id, "language": language, "name": name, "isDraft": False}},
            media_body=media).execute()
        return True
    except Exception as exc:
        status = getattr(getattr(exc, "resp", None), "status", "")
        reason = ""
        try:
            reason = json.loads(exc.content.decode("utf-8"))["error"]["errors"][0].get("reason", "")
        except Exception:
            pass
        hint = " (the Google token lacks the youtube.force-ssl scope: re-authorise it)" if status == 403 else ""
        print(f"English captions not uploaded ({type(exc).__name__} {status} {reason}){hint}; "
              "captions are also burned into the picture")
        return False


def add_to_playlist(vid, title, description=""):
    """Put the video in a playlist named `title` (created once, public). Playlists lift session watch time and
    give the channel topic pages that search can index. Non-fatal: returns the playlist id or None."""
    try:
        playlist_id = None
        token = None
        for _ in range(4):                                     # at most 200 playlists scanned
            page = yt().playlists().list(part="snippet", mine=True, maxResults=50, pageToken=token).execute()
            for item in page.get("items", []):
                if str(item["snippet"].get("title", "")).strip().lower() == title.strip().lower():
                    playlist_id = item["id"]
                    break
            token = page.get("nextPageToken")
            if playlist_id or not token:
                break
        if not playlist_id:
            playlist_id = yt().playlists().insert(part="snippet,status", body={
                "snippet": {"title": title[:150], "description": description[:4000], "defaultLanguage": "en"},
                "status": {"privacyStatus": "public"}}).execute()["id"]
        yt().playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
        return playlist_id
    except Exception as exc:
        status = getattr(getattr(exc, "resp", None), "status", "")
        print(f"playlist not updated ({type(exc).__name__} {status})")
        return None


def strip_internal_tags(vid):
    """Remove the private upload-recovery tag once the upload is recorded; failure is harmless."""
    try:
        snippet = yt().videos().list(part="snippet", id=vid).execute()["items"][0]["snippet"]
        tags = snippet.get("tags", [])
        kept = [t for t in tags if not str(t).startswith("yt-auto24-id-")]
        if kept != tags:
            snippet["tags"] = kept
            yt().videos().update(part="snippet", body={"id": vid, "snippet": snippet}).execute()
        return True
    except Exception as exc:
        print(f"internal tag not removed ({type(exc).__name__})")
        return False
