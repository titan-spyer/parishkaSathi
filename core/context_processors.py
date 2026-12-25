from core.services.gdrive import get_drive_folder_url, is_drive_configured


def drive_meta(request):
    return {
        "drive_configured": is_drive_configured(),
        "drive_folder_url": get_drive_folder_url(),
    }
