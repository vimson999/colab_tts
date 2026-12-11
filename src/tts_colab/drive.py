"""Google Drive transport. Authentication stays on each host Mac."""
from __future__ import annotations

from pathlib import Path


SCOPE = ["https://www.googleapis.com/auth/drive.file"]
FOLDER_MIME = "application/vnd.google-apps.folder"


def service(client_secret: Path, token_path: Path):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise RuntimeError("请安装 Drive 依赖：python -m pip install -e '.[drive]'") from exc
    token_path.parent.mkdir(parents=True, exist_ok=True)
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPE) if token_path.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not client_secret.is_file():
                raise FileNotFoundError(f"缺少 Google OAuth 客户端文件：{client_secret}")
            creds = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPE).run_local_server(port=0)
        token_path.write_text(creds.to_json())
        token_path.chmod(0o600)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


class DriveStore:
    def __init__(self, client_secret: Path, token_path: Path, root_id: str):
        self.api = service(client_secret, token_path)
        self.root_id = root_id

    def _child(self, parent_id: str, name: str):
        safe = name.replace("\\", "\\\\").replace("'", "\\'")
        query = f"'{parent_id}' in parents and name = '{safe}' and trashed = false"
        result = self.api.files().list(q=query, fields="files(id,name,mimeType)", page_size=100).execute()
        files = result.get("files", [])
        if len(files) > 1:
            raise RuntimeError(f"Drive 同一目录中有重名项：{name}")
        return files[0] if files else None

    def _folder(self, path: str, create: bool) -> str:
        parent = self.root_id
        for name in filter(None, path.split("/")):
            if name in (".", ".."):
                raise ValueError("Drive 路径不能包含 . 或 ..")
            item = self._child(parent, name)
            if item is None:
                if not create:
                    raise FileNotFoundError(path)
                item = self.api.files().create(
                    body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent]}, fields="id,mimeType"
                ).execute()
            if item["mimeType"] != FOLDER_MIME:
                raise NotADirectoryError(name)
            parent = item["id"]
        return parent

    def upload(self, local: Path, remote: str) -> str:
        from googleapiclient.http import MediaFileUpload
        parts = Path(remote).parts
        if not parts or Path(remote).is_absolute() or any(p in (".", "..") for p in parts):
            raise ValueError("无效的 Drive 相对路径")
        parent = self._folder("/".join(parts[:-1]), create=True)
        existing = self._child(parent, parts[-1])
        media = MediaFileUpload(str(local), resumable=True)
        if existing:
            if existing["mimeType"] == FOLDER_MIME:
                raise IsADirectoryError(remote)
            result = self.api.files().update(fileId=existing["id"], media_body=media, fields="id").execute()
        else:
            result = self.api.files().create(
                body={"name": parts[-1], "parents": [parent]}, media_body=media, fields="id"
            ).execute()
        return result["id"]

    def download(self, remote: str, local: Path) -> Path:
        from googleapiclient.http import MediaIoBaseDownload
        parts = Path(remote).parts
        if not parts or Path(remote).is_absolute() or any(p in (".", "..") for p in parts):
            raise ValueError("无效的 Drive 相对路径")
        parent = self._folder("/".join(parts[:-1]), create=False)
        item = self._child(parent, parts[-1])
        if item is None:
            raise FileNotFoundError(remote)
        local.parent.mkdir(parents=True, exist_ok=True)
        temp = local.with_suffix(local.suffix + ".partial")
        with temp.open("wb") as handle:
            downloader = MediaIoBaseDownload(handle, self.api.files().get_media(fileId=item["id"]))
            done = False
            while not done:
                _, done = downloader.next_chunk()
        temp.replace(local)
        return local


def create_root(client_secret: Path, token_path: Path, name: str) -> str:
    api = service(client_secret, token_path)
    safe = name.replace("\\", "\\\\").replace("'", "\\'")
    result = api.files().list(q=f"name = '{safe}' and mimeType = '{FOLDER_MIME}' and trashed = false",
                              fields="files(id,name)", page_size=100).execute()
    files = result.get("files", [])
    if len(files) > 1:
        raise RuntimeError(f"Drive 中有多个同名项目文件夹：{name}；请手动指定 folder ID")
    if files:
        return files[0]["id"]
    return api.files().create(body={"name": name, "mimeType": FOLDER_MIME}, fields="id").execute()["id"]
