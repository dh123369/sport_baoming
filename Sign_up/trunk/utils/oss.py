import oss2
from django.conf import settings

auth = oss2.Auth(
    settings.ACCESS_KEY_ID,
    settings.ACCESS_KEY_SECRET
)

bucket = oss2.Bucket(
    auth,
    settings.ENDPOINT,
    settings.BUCKET_NAME
)

def upload_pdf(pdf_bytes, file_name):

    oss_path = f"pdf/{file_name}"

    # 上传文件
    bucket.put_object(oss_path, pdf_bytes)

    # 返回访问地址
    file_url = f"https://{settings.BUCKET_NAME}.{settings.ENDPOINT.replace('https://', '')}/{oss_path}"

    return file_url