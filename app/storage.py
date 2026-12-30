"""文件放哪、怎么算指纹、怎么变成公网链接。"""
import hashlib
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from app import db, settings
from app.media import ffmpeg
from app.providers.common import ProviderError
from app.providers.registry import STORAGE, MissingInfo

IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
VIDEOS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}


def kind_of(name: str) -> str | None:
    suffix = Path(name).suffix.lower()
    return "image" if suffix in IMAGES else "video" if suffix in VIDEOS else None


def add_upload(source: Path, name: str) -> str:
    """把用户的文件收进 data/uploads，返回文件编号。"""
    kind = kind_of(name)
    if kind is None:
        raise ValueError(f"不认识这种文件：{name}。图片要 {'、'.join(sorted(IMAGES))}，视频要 {'、'.join(sorted(VIDEOS))}")
    if not source.is_file():
        raise ValueError(f"找不到文件 {source}")
    if source.stat().st_size > (most := settings.load().app["limits"][f"{kind}_mb"]) * 1024 * 1024:
        raise ValueError(f"{name} 太大了，{'图片' if kind == 'image' else '视频'}一个最大 {most} MB")
    try:
        if kind == "video":
            ffmpeg.probe(source)
        else:
            with Image.open(source) as img:
                img.load()
    except (OSError, Image.DecompressionBombError, ffmpeg.MediaError) as e:
        raise ValueError(f"{name} 打不开，可能没传完整，换一份再试") from e
    asset_id = db.new_id()
    out = settings.DATA / "uploads" / f"{asset_id}{Path(name).suffix.lower()}"
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out)
    return db.add_asset(out, kind, name=name, asset_id=asset_id)


def small(path: Path, width: int) -> Path:
    """给网页用的小图，做过一次就存着。视频给其中一帧。"""
    mark = hashlib.sha256(f"{path}{path.stat().st_mtime_ns}{width}".encode()).hexdigest()[:20]
    out = settings.DATA / "cache" / f"{mark}.jpg"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as side:           # 先在旁边做好再搬过去，免得别人读到一半
        shot = ffmpeg.frame(path, ffmpeg.probe(path).duration_s * 0.9, Path(side) / "frame.png") if kind_of(path.name) == "video" else path
        with Image.open(shot) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):                          # 透明的地方垫白，不然会变黑
                img = img.convert("RGBA")
                img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img)
            img = img.convert("RGB")
            img.thumbnail((width, width * 4), Image.LANCZOS)
            img.save(Path(side) / out.name, quality=86, optimize=True)
        (Path(side) / out.name).replace(out)
    return out


def project_dir(pid: str) -> Path:
    out = settings.DATA / "projects" / pid
    out.mkdir(parents=True, exist_ok=True)
    return out


def sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:20]


def publish(path: Path, env: dict[str, str]) -> str:
    """有的模型只收公网链接。传到 S3 兼容的对象存储，给一个链接。"""
    if missing := [k for k in STORAGE if not env.get(k)]:
        raise MissingInfo(f"这个模型只收公网链接，缺对象存储：{'、'.join(missing)}。怎么填看 配置说明.md 最后一节")
    import boto3                                # 只有这里用，用到再载入
    from boto3.exceptions import Boto3Error
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError
    host = urlsplit(env["S3_ENDPOINT"]).hostname or ""
    area = re.search(r"(?:cn|ap|us|eu|ca|sa|me|af)-[a-z]+\d*(?:-\d+)?", host)
    # 国内两家都只认“桶名写在域名里”的地址，签名里的地域要跟地址一致，也不收 SDK 默认的分块校验上传。本机的地址没有域名，只能把桶名写进路径
    style = "path" if re.fullmatch(r"localhost|[\d.]+", host) else "virtual"
    rules = Config(signature_version="s3v4", s3={"addressing_style": style}, request_checksum_calculation="when_required", response_checksum_validation="when_required")
    client = boto3.client("s3", endpoint_url=env["S3_ENDPOINT"], aws_access_key_id=env["S3_ACCESS_KEY"], aws_secret_access_key=env["S3_SECRET_KEY"],
                          region_name=area[0] if area else "us-east-1", config=rules)
    key = f"shop-video/{sha(path)}{path.suffix}"
    try:
        client.upload_file(str(path), env["S3_BUCKET"], key, ExtraArgs={"ContentType": "video/mp4" if path.suffix == ".mp4" else "image/png"})
    except (Boto3Error, BotoCoreError, ClientError) as e:
        why = re.sub(r"^Failed to upload .*? to \S+: ", "", str(e))      # 开头那截带着本机的文件夹，不给用户看
        raise ProviderError(f"没能传到对象存储，检查 .env 里 S3_ 开头的几项：{why[:300]}") from e
    if base := env.get("S3_PUBLIC_BASE"):
        return f"{base.rstrip('/')}/{key}"
    return client.generate_presigned_url("get_object", Params={"Bucket": env["S3_BUCKET"], "Key": key}, ExpiresIn=24 * 3600)
