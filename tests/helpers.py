def file_entry(path, size=0, **extra):
    item = {
        "Path": path,
        "Name": path.rsplit("/", 1)[-1],
        "Size": size,
        "MimeType": "application/octet-stream",
        "ModTime": "2024-01-02T03:04:05.123456789Z",
        "IsDir": False,
    }
    item.update(extra)
    return item


def dir_entry(path, **extra):
    item = {
        "Path": path,
        "Name": path.rsplit("/", 1)[-1],
        "Size": -1,
        "MimeType": "inode/directory",
        "ModTime": "2024-01-02T03:04:05Z",
        "IsDir": True,
    }
    item.update(extra)
    return item
