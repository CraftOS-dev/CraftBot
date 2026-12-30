from agent_core import action


@action(
    name="read_file",
    effects=[], kind="read", path_params=["file_path"],
    description="Reads a file and returns its contents with line numbers. PDF files are returned as their extracted text (text layer only, one '## Page N' heading per page). By default reads up to 2000 lines from the beginning. Use offset and limit parameters to read specific sections of large files. To read text exactly, including lines too long to show whole (such as a saved long user message), pass char_offset instead: the text then comes back as is, by character, without line numbers. For searching within files, use grep_files instead.",
    mode="CLI",
    action_sets=["core"],
    input_schema={
        "file_path": {
            "type": "string",
            "required": True,
            "example": "/workspace/document.txt",
            "description": "Absolute path to the text file to read.",
        },
        "encoding": {
            "type": "string",
            "required": False,
            "example": "utf-8",
            "description": "File encoding. Defaults to 'utf-8'.",
        },
        "offset": {
            "type": "integer",
            "required": False,
            "example": 0,
            "description": "Line number to start reading from (0-based). Default is 0 (start from beginning).",
        },
        "limit": {
            "type": "integer",
            "required": False,
            "example": 500,
            "description": "Maximum number of lines to read. Default is 2000. Use smaller values for focused reading of large files.",
        },
        "max_line_length": {
            "type": "integer",
            "required": False,
            "example": 500,
            "description": "Maximum characters per line before truncation. Default is 2000. Lines exceeding this will be truncated with '...'.",
        },
        "char_offset": {
            "type": "integer",
            "required": False,
            "example": 0,
            "description": "Read by character instead of by line: returns the file's exact text from this 0-based character position, up to 80,000 characters, without line numbers or line truncation. When more remains, a final '[read_file: ...]' line (not part of the file) gives the char_offset to continue from. offset, limit and max_line_length are then ignored.",
        },
    },
    output_schema={
        "status": {
            "type": "string",
            "example": "success",
            "description": "'success' or 'error'.",
        },
        "content": {
            "type": "string",
            "example": "     1\tFirst line\n     2\tSecond line\n",
            "description": "File content with line numbers in 'cat -n' format. Each line is prefixed with its 1-based line number and a tab. When the read is partial (more lines above/below) or any line was truncated, a trailing '[read_file: ...]' footer states the range shown, how many lines lie outside it, and the offset to continue from.",
        },
        "total_lines": {
            "type": "integer",
            "example": 150,
            "description": "Total number of lines in the file.",
        },
        "lines_returned": {
            "type": "integer",
            "example": 150,
            "description": "Number of lines actually returned in this response.",
        },
        "offset": {
            "type": "integer",
            "example": 0,
            "description": "The offset that was used for this read.",
        },
        "has_more": {
            "type": "boolean",
            "example": False,
            "description": "True if there are more lines beyond what was returned. Use offset + lines_returned for the next read.",
        },
        "truncated_lines": {
            "type": "integer",
            "example": 0,
            "description": "How many returned lines were cut at max_line_length. Non-zero means some content is not shown; re-read with a larger max_line_length if a truncated line matters.",
        },
        "total_chars": {
            "type": "integer",
            "example": 26014,
            "description": "With char_offset: total number of characters in the file.",
        },
        "char_offset": {
            "type": "integer",
            "example": 0,
            "description": "With char_offset: the character position this read started at.",
        },
        "message": {
            "type": "string",
            "description": "Error message if status is 'error'.",
        },
    },
    test_payload={
        "file_path": "/workspace/test.txt",
        "offset": 0,
        "limit": 2000,
        "simulated_mode": True,
    },
    icon="FileText",
)
def read_file(input_data: dict) -> dict:
    import os

    simulated_mode = input_data.get("simulated_mode", False)

    if simulated_mode:
        return {
            "status": "success",
            "content": "     1\tTest file content\n     2\tSecond line\n",
            "total_lines": 2,
            "lines_returned": 2,
            "offset": 0,
            "has_more": False,
            "truncated_lines": 0,
        }

    file_path = input_data.get("file_path", "")
    encoding = input_data.get("encoding", "utf-8")

    # Parse offset with default
    try:
        offset = int(input_data.get("offset", 0))
    except (TypeError, ValueError):
        offset = 0

    # Parse limit with default
    try:
        limit = int(input_data.get("limit", 2000))
    except (TypeError, ValueError):
        limit = 2000

    # Parse max_line_length with default
    try:
        max_line_length = int(input_data.get("max_line_length", 2000))
    except (TypeError, ValueError):
        max_line_length = 2000

    # Normalize values
    if offset < 0:
        offset = 0
    if limit <= 0:
        limit = 2000
    if max_line_length <= 0:
        max_line_length = 2000

    # Character mode (char_offset given): the exact text, no line numbers,
    # no line truncation. Line mode cannot show a line longer than
    # max_line_length whole, nor page past one longer than the output cap.
    char_offset = input_data.get("char_offset")
    if char_offset is not None:
        try:
            char_offset = max(0, int(char_offset))
        except (TypeError, ValueError):
            char_offset = 0

    # Total byte cap on the payload. `limit` bounds LINES and
    # `max_line_length` bounds each line, but limit*max_line_length is
    # multi-megabyte in the worst case. read_file is exempt from event-stream
    # externalization (it IS the retrieval path for externalized content), so
    # an uncapped read lands verbatim in the prompt and can blow the
    # summarization threshold on its own. 80000 chars ~= 20k tokens, safely
    # under the 30k threshold; the agent pages with offset for the rest.
    MAX_CONTENT_CHARS = 80000

    if not file_path:
        return {
            "status": "error",
            "content": "",
            "total_lines": 0,
            "lines_returned": 0,
            "offset": 0,
            "has_more": False,
            "message": "file_path is required.",
        }

    from app.security.paths import check_file_access

    refused = check_file_access(file_path, write=False)
    if refused:
        return {
            "status": "error",
            "content": "",
            "total_lines": 0,
            "lines_returned": 0,
            "offset": 0,
            "has_more": False,
            "message": refused,
        }

    if not os.path.isfile(file_path):
        return {
            "status": "error",
            "content": "",
            "total_lines": 0,
            "lines_returned": 0,
            "offset": 0,
            "has_more": False,
            "message": f"File not found: {file_path}",
        }

    try:
        if file_path.lower().endswith(".pdf"):
            # PDFs: extracted text layer only (images ignored) — the same
            # preprocessing the memory indexer uses, so what this action
            # returns matches what got indexed.
            from pathlib import Path

            from agent_core.core.impl.memory.text_extract import extract_text

            all_lines = [
                line + "\n" for line in extract_text(Path(file_path)).splitlines()
            ]
        else:
            # newline="": line endings stay as written (each line still ends
            # at \n, \r\n or \r), so character positions, here and in
            # character mode, are the file's own.
            with open(
                file_path, "r", encoding=encoding, errors="replace", newline=""
            ) as f:
                all_lines = f.readlines()

        if char_offset is not None:
            text = "".join(all_lines)
            total_chars = len(text)
            start = min(char_offset, total_chars)
            end = min(start + MAX_CONTENT_CHARS, total_chars)
            content = text[start:end]
            if char_offset >= total_chars and total_chars:
                note = (
                    f"char_offset {char_offset} is at or past the end of the file "
                    f"({total_chars} characters)"
                )
            elif end < total_chars:
                note = (
                    f"showing characters {start}-{end} of {total_chars}; "
                    f"{total_chars - end} more remain, continue with "
                    f"char_offset={end}"
                )
            elif start:
                note = f"showing characters {start}-{end} of {total_chars}; end of file"
            else:
                note = ""
            if note:
                # On a line of its own, after the text exactly as it is.
                content += f"\n[read_file: {note}]"
            return {
                "status": "success",
                "content": content,
                "char_offset": start,
                "chars_returned": end - start,
                "total_chars": total_chars,
                "has_more": end < total_chars,
            }

        total_lines = len(all_lines)

        # Apply offset and limit
        end_idx = min(offset + limit, total_lines)
        selected_lines = all_lines[offset:end_idx]

        # Format with line numbers (1-based, matching cat -n format)
        formatted_lines = []
        used = 0
        capped_at = None
        truncated_lines = 0
        for i, line in enumerate(selected_lines, start=offset + 1):
            line_content = line.rstrip("\n\r")
            # Truncate long lines
            if len(line_content) > max_line_length:
                line_content = line_content[:max_line_length] + "..."
                truncated_lines += 1
            # Format line number with right-alignment (6 chars) + tab + content
            formatted = f"{i:>6}\t{line_content}"
            if used + len(formatted) + 1 > MAX_CONTENT_CHARS:
                capped_at = i
                break
            formatted_lines.append(formatted)
            used += len(formatted) + 1

        lines_returned = len(formatted_lines)
        has_more = (offset + lines_returned) < total_lines
        # Clamp: a caller can pass an offset past EOF, which would otherwise
        # print "lines 461-460" and a negative "below" count.
        lines_above = min(offset, total_lines)
        lines_below = max(0, total_lines - (offset + lines_returned))

        content = "\n".join(formatted_lines)
        if formatted_lines:
            content += "\n"

        # Inline position footer. total_lines/has_more are ALSO returned as
        # fields, but out-of-band metadata gets ignored: the agent reads
        # `content` and stops, unaware it saw lines 1-220 of 253 or that a
        # data line was cut at max_line_length. Restating those facts inside
        # the content makes "what I did NOT see" impossible to miss, which is
        # what turns sequential paging into something the agent does reliably
        # instead of re-reading overlapping windows. Emitted only when the
        # read is partial or truncated, so a clean whole-file read stays clean.
        # The line at offset alone is longer than the output cap: paging by
        # line cannot get past it (the next offset would be this one again).
        stuck_at = None
        if capped_at is not None and lines_returned == 0:
            stuck_at = sum(len(line) for line in all_lines[:offset])
        notes = []
        if stuck_at is not None:
            notes.append(
                f"line {offset + 1} alone is longer than {MAX_CONTENT_CHARS} "
                f"characters; read it by character with char_offset={stuck_at}"
            )
        elif lines_returned == 0 and total_lines:
            notes.append(
                f"offset {offset} is at or past end of file ({total_lines} lines)"
            )
        elif lines_above or lines_below:
            note = (
                f"showing lines {offset + 1}-{offset + lines_returned} of {total_lines}"
            )
            if lines_above:
                note += f", {lines_above} above"
            if lines_below:
                note += f", {lines_below} below"
            notes.append(note)
        if truncated_lines:
            notes.append(
                f"{truncated_lines} line(s) truncated at {max_line_length} chars "
                f"(raise max_line_length, or read them whole with char_offset)"
            )
        if has_more and stuck_at is None:
            notes.append(f"continue with offset={offset + lines_returned}")
        if notes:
            content += "[read_file: " + "; ".join(notes) + "]\n"

        result = {
            "status": "success",
            "content": content,
            "total_lines": total_lines,
            "lines_returned": lines_returned,
            "offset": offset,
            "has_more": has_more,
            "truncated_lines": truncated_lines,
        }
        if stuck_at is not None:
            result["message"] = (
                f"Line {capped_at} alone is longer than the {MAX_CONTENT_CHARS}-char "
                f"cap. Call again with char_offset={stuck_at} to read it."
            )
        elif capped_at is not None:
            result["message"] = (
                f"Output capped at {MAX_CONTENT_CHARS} chars; stopped at line "
                f"{capped_at}. Call again with offset={offset + lines_returned} to continue."
            )
        return result
    except Exception as e:
        return {
            "status": "error",
            "content": "",
            "total_lines": 0,
            "lines_returned": 0,
            "offset": 0,
            "has_more": False,
            "message": str(e),
        }
