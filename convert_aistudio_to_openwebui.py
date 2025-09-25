import argparse
import json
import os
import sys
import tempfile
import uuid
from datetime import datetime


def _reasoning_block(thoughts):
    text = "\n\n".join(thoughts)
    return (
        '<details type="reasoning" done="true">\n<summary>Reasoning</summary>\n'
        f'{text}\n</details>'
    )


def _iter_messages(chunks):
    pending = []
    for chunk in chunks:
        parts = chunk.get("parts") or []
        thoughts = [p["text"] for p in parts if p.get("thought") and p.get("text")]
        text = chunk.get("text") or "".join(
            p["text"] for p in parts if not p.get("thought") and p.get("text")
        )

        if chunk.get("isThought"):
            pending.extend(thoughts)
            if not thoughts and text:
                pending.append(text)
            continue

        if chunk.get("role") == "user":
            # A new user turn closes the previous one, even if it had no final answer.
            if pending:
                yield "assistant", _reasoning_block(pending)
                pending.clear()
            yield "user", text
            continue

        pending.extend(thoughts)
        if thoughts and not text:
            continue
        if pending:
            block = _reasoning_block(pending)
            text = f"{block}\n\n{text}" if text else block
            pending.clear()
        yield "assistant", text

    if pending:
        yield "assistant", _reasoning_block(pending)


def convert_aistudio_to_openwebui(aistudio_data, filename=None):
    """Convert one AI Studio export to Open WebUI's chat import format."""
    chunks = aistudio_data.get("chunkedPrompt", {}).get("chunks", [])
    if not chunks:
        return []

    chat_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    messages = {}
    messages_list = []
    parent_id = None

    base_timestamp = int(datetime.now().timestamp())

    for message_index, (role, content) in enumerate(_iter_messages(chunks)):
        message_id = str(uuid.uuid4())
        message = {
            "id": message_id,
            "parentId": parent_id,
            "childrenIds": [],
            "role": role,
            "content": content,
            "timestamp": base_timestamp + message_index
        }

        if role == "assistant":
            message["model"] = aistudio_data.get("runSettings", {}).get("model", "unknown")
            message["modelName"] = "Converted from AIStudio"
            message["modelIdx"] = 0
            message["done"] = True

        messages[message_id] = message
        messages_list.append(message)

        if parent_id and parent_id in messages:
            messages[parent_id]["childrenIds"].append(message_id)

        parent_id = message_id

    if filename:
        title = os.path.splitext(os.path.basename(filename))[0]
    else:
        title = "AIStudio Conversation"
        if messages_list and messages_list[0]["role"] == "user":
            title = messages_list[0]["content"][:50] + "..." if len(messages_list[0]["content"]) > 50 else messages_list[0]["content"]

    openwebui_chat = {
        "id": chat_id,
        "user_id": user_id,
        "title": title,
        "chat": {
            "id": "",
            "title": title,
            "models": [aistudio_data.get("runSettings", {}).get("model", "unknown")],
            "params": {},
            "history": {
                "messages": messages,
                "currentId": parent_id
            },
            "messages": messages_list,
            "tags": [],
            "timestamp": base_timestamp,
            "files": []
        },
        "updated_at": base_timestamp,
        "created_at": base_timestamp,
        "archived": False,
        "pinned": False,
        "meta": {
            "tags": ["aistudio", "converted"]
        }
    }

    return [openwebui_chat]


def process_file(input_path, output_path):
    try:
        if os.path.exists(output_path) and os.path.samefile(input_path, output_path):
            raise ValueError("input and output refer to the same file")
        with open(input_path, 'r', encoding='utf-8') as f:
            aistudio_data = json.load(f)

        openwebui_data = convert_aistudio_to_openwebui(aistudio_data, os.path.basename(input_path))

        output_dir = os.path.dirname(os.path.abspath(output_path))
        with tempfile.TemporaryDirectory(dir=output_dir) as tmp:
            staging_path = os.path.join(tmp, "chat.json")
            with open(staging_path, 'w', encoding='utf-8') as f:
                json.dump(openwebui_data, f, ensure_ascii=False, indent=2)
            os.replace(staging_path, output_path)

        print(f"Successfully converted {input_path} to {output_path}")
        return True
    except Exception as e:
        print(f"Error converting {input_path}: {e}", file=sys.stderr)
        return False


def process_directory(input_dir, output_dir):
    if os.path.isdir(output_dir) and os.path.samefile(input_dir, output_dir):
        raise ValueError("input and output must be different directories")

    filenames = os.listdir(input_dir)
    os.makedirs(output_dir, exist_ok=True)
    jobs = []
    with tempfile.TemporaryDirectory(dir=output_dir) as reserved_names:
        for filename in filenames:
            input_path = os.path.join(input_dir, filename)
            if os.path.isdir(input_path):
                continue
            output_name = filename if filename.endswith('.json') else filename + '.json'
            output_path = os.path.join(output_dir, output_name)
            # Check aliases using the destination filesystem's own case and Unicode rules.
            try:
                os.mkdir(os.path.join(reserved_names, output_name))
            except FileExistsError:
                raise ValueError(f"multiple inputs map to {output_path}; rename one and retry") from None
            jobs.append((input_path, output_path))

    success_count = sum(process_file(src, dest) for src, dest in jobs)
    error_count = len(jobs) - success_count
    print(f"Conversion complete: {success_count} successful, {error_count} errors")
    return error_count == 0


def main():
    parser = argparse.ArgumentParser(description='Convert AIStudio chat files to OpenWebUI format')
    parser.add_argument('input', help='Input file or directory path')
    parser.add_argument('output', help='Output file or directory path')
    parser.add_argument('--batch', action='store_true', help='Process multiple files in batch mode')

    args = parser.parse_args()

    try:
        if args.batch or os.path.isdir(args.input):
            return process_directory(args.input, args.output)
        return process_file(args.input, args.output)
    except (OSError, ValueError) as e:
        print(f"Conversion failed: {e}", file=sys.stderr)
        return False


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
