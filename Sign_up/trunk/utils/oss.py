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

    bucket = oss2.Bucket(
        auth,
        "https://oss-cn-beijing.aliyuncs.com",
        "java-waimai01"
    )

    return f"https://{settings.BUCKET_NAME}.oss-cn-hangzhou.aliyuncs.com/{oss_path}"