from agent_core import action


@action(
    name="write_file",
    effects=["write_files"],
    description="Write or overwrite a text file with the provided content. Creates parent directories if they don't exist.",
    mode="CLI",
    action_sets=["core"],
    parallelizable=True,
    input_schema={
        "file_path": {
            "type": "string",
            "required": True,
            "example": "/workspace/output.txt",
            "description": "Absolute path to the file to write.",
        },
        "content": {
            "type": "string",
            "required": True,
            "example": "Hello, World!",
            "description": "Content to write to the file.",
        },
        "encoding": {
            "type": "string",
            "required": False,
            "example": "utf-8",
            "description": "File encoding. Defaults to 'utf-8'.",
        },
        "mode": {
            "type": "string",
            "required": False,
            "example": "overwrite",
            "description": "Write mode: 'overwrite' or 'append'. Defaults to 'overwrite'.",
        },
    },
    output_schema={
        "status": {
            "type": "string",
            "example": "success",
            "description": "'success' or 'error'.",
        },
        "file_path": {"type": "string", "description": "Path to the written file."},
        "bytes_written": {"type": "integer", "description": "Number of bytes written."},
        "message": {
            "type": "string",
            "description": "Error message if status is 'error'.",
        },
    },
    test_payload={
        "file_path": "/workspace/test_output.txt",
        "content": "Test content",
        "simulated_mode": True,
    },
    display_param="file_path",
    icon="FilePlus",
)
def write_file(input_data: dict) -> dict:
    import os

    from app.utils.file_locks import get_file_lock

    simulated_mode = input_data.get("simulated_mode", False)

    if simulated_mode:
        return {
            "status": "success",
            "file_path": input_data.get("file_path", "/workspace/test_output.txt"),
            "bytes_written": len(input_data.get("content", "")),
        }

    file_path = input_data.get("file_path", "")
    content = input_data.get("content", "")
    encoding = input_data.get("encoding", "utf-8")
    write_mode = input_data.get("mode", "overwrite").lower()

    if not file_path:
        return {
            "status": "error",
            "file_path": "",
            "bytes_written": 0,
            "message": "file_path is required.",
        }

    if write_mode not in ("overwrite", "append"):
        return {
            "status": "error",
            "file_path": "",
            "bytes_written": 0,
            "message": "mode must be 'overwrite' or 'append'.",
        }

    from app.security.paths import check_file_access

    refused = check_file_access(file_path, write=True)
    if refused:
        return {
            "status": "error",
            "file_path": file_path,
            "bytes_written": 0,
            "message": refused,
        }

    lock = get_file_lock(file_path)

    try:
        with lock:
            # Create parent directories if needed
            parent_dir = os.path.dirname(file_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)

            if "[REDACTED" in content:
                from app.security.output_redact import mask_written_back

                try:
                    with open(file_path, encoding=encoding, errors="replace") as f:
                        before = f.read()
                except OSError:
                    before = ""
                after = content if write_mode == "overwrite" else before + content
                refused = mask_written_back(before, after)
                if refused:
                    return {"status": "error", "file_path": file_path, "bytes_written": 0, "message": refused}

            from app.security import memory_guard

            file_mode = "w" if write_mode == "overwrite" else "a"
            with memory_guard.tracking(file_path) as guarded:
                with open(file_path, file_mode, encoding=encoding) as f:
                    bytes_written = f.write(content)

            result = {
                "status": "success",
                "file_path": file_path,
                "bytes_written": bytes_written,
            }
            from app.security.skill_scan import written_skill_note

            notes = [n for n in (guarded.note(), written_skill_note(file_path)) if n]
            if notes:
                result["message"] = " ".join(notes)
            return result
    except Exception as e:
        return {
            "status": "error",
            "file_path": "",
            "bytes_written": 0,
            "message": str(e),
        }
