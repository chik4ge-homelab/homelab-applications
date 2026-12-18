#!/usr/bin/env python3
"""Measure the deployed Mistral 5 GGUF server through its local HTTP port."""
import argparse
import base64
import json
import os
import struct
import urllib.request
import zlib


def red_image():
    def chunk(kind, data):
        return (struct.pack("!I", len(data)) + kind + data
                + struct.pack("!I", zlib.crc32(kind + data) & 0xffffffff))

    size = 56
    pixels = (b"\0" + bytes((255, 0, 0)) * size) * size
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!2I5B", size, size, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18083")
    parser.add_argument("--model", default="mistral-5-nano-lamq-24gb")
    parser.add_argument("--long", action="store_true", help="also run the 256K test")
    parser.add_argument("--long-image-only", action="store_true",
                        help="test image input near the 256K context limit")
    args = parser.parse_args()
    headers = {"Content-Type": "application/json"}
    if key := os.environ.get("LLAMA_API_KEY"):
        headers["Authorization"] = "Bearer " + key

    def request(path, payload):
        req = urllib.request.Request(args.url.rstrip("/") + path, json.dumps(payload).encode(), headers)
        with urllib.request.urlopen(req, timeout=3600) as response:
            return json.load(response)

    def completion(label, prompt, count):
        result = request("/completion", {"prompt": prompt, "n_predict": count, "temperature": 0,
                                         "cache_prompt": False, "ignore_eos": True})
        print(label, json.dumps(result["timings"], ensure_ascii=False), flush=True)

    if args.long_image_only:
        result = request("/v1/chat/completions", {
            "model": args.model, "temperature": 0, "max_tokens": 128, "cache_prompt": False,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": "sample " * 261500 + "What color is this image? Answer briefly."},
                {"type": "image_url", "image_url": {"url": red_image()}}
            ]}]
        })
        print("image_256k", json.dumps({
            "usage": result.get("usage"), "timings": result.get("timings"),
            "message": result["choices"][0]["message"]
        }, ensure_ascii=False), flush=True)
        return

    completion("warmup", "Hello", 1)
    for size in (4096, 16384, 65536):
        completion(f"prefill_{size}", "sample " * size + "Reply OK.", 1)
    completion("decode_short", "List the integers from 1 to 1000, separated by commas.", 1024)
    vision = request("/v1/chat/completions", {"model": args.model, "temperature": 0, "max_tokens": 128,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "What color is this image? Answer briefly."},
                     {"type": "image_url", "image_url": {"url": red_image()}}]}]})
    print("vision", json.dumps(vision["choices"][0]["message"], ensure_ascii=False), flush=True)
    tools = [{"type": "function", "function": {"name": "get_weather", "description": "Get weather for a city.",
              "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
    result = request("/v1/chat/completions", {"model": args.model, "temperature": 0, "max_tokens": 256,
                     "messages": [{"role": "user", "content": "Use get_weather for Tokyo."}], "tools": tools})
    print("tools", json.dumps(result["choices"][0]["message"], ensure_ascii=False), flush=True)
    if args.long:
        completion("context_256k", "sample " * 261918 + "List the integers from 1 to 1000.", 128)


if __name__ == "__main__":
    main()
