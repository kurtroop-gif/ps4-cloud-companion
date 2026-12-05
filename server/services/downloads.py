from server.formats.archive_safety import DOWNLOAD_HEADERS, safe_attachment


def attachment_options(filename):
    return {"filename": safe_attachment(filename), "headers": DOWNLOAD_HEADERS.copy()}
