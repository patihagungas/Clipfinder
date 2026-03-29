import yt_dlp
with yt_dlp.YoutubeDL({"quiet": True, "cookiesfrombrowser": ("chrome",)}) as ydl:
    info = ydl.extract_info("https://www.youtube.com/watch?v=2f_BvbxPIq4", download=False)
    for f in info["formats"]:
        vcodec = f.get("vcodec", "none")
        if vcodec != "none":
            mb = int(f.get("filesize_approx") or f.get("filesize") or 0) // 1024 // 1024
            proto = f.get("protocol", "?")
            print(f"{f['format_id']:6}  {str(f.get('height','?')):6}  {vcodec[:14]:14}  {f.get('ext','?'):4}  {proto:10}  {mb:4}MB")
