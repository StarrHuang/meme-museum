"""为私有上传提供可选的 S3 归档与本地审核缓存。"""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from flask import current_app

def _target(path):
    """将馆内私有路径转换为存储桶的对象名。"""
    bucket=os.getenv("MUSEUM_S3_BUCKET")
    if not bucket:
        return None
    import boto3
    root=Path(current_app.config["DATA_DIR"]).resolve()
    key=Path(path).resolve().relative_to(root).as_posix()
    client=boto3.client("s3",endpoint_url=os.getenv("MUSEUM_S3_ENDPOINT") or None)
    return client,bucket,"uploads/"+key

def mirror(path):
    """把私有媒体归档到部署者独立控制的对象存储。"""
    target=_target(path)
    if target:
        client,bucket,key=target
        client.upload_file(str(path),bucket,key)

def hydrate(path):
    """在业务层已校验权限后恢复缓存，原子替换避免读取半个文件。"""
    path=Path(path)
    if path.exists():
        return path
    target=_target(path)
    if target:
        client,bucket,key=target
        path.parent.mkdir(parents=True,exist_ok=True)
        with NamedTemporaryFile(dir=path.parent,delete=False) as temp:
            client.download_fileobj(bucket,key,temp)
        os.replace(temp.name,path)
    return path
