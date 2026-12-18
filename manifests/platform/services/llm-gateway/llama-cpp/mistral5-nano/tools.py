"""Mistral V15 tool tokens for the Nano server."""

import json
import uuid
from contextlib import closing


def encode_messages(tok, messages, tools, effort, image_tokens=(), image_placeholder=None):
    s = tok.special
    ids = [tok.bos]
    first_user = True
    seen_turn = False
    images = iter(image_tokens)
    for message in messages:
        role = message["role"]
        content = message.get("content", "")
        if role == "system" and not seen_turn:
            ids += [s["[SYSTEM_PROMPT]"], *tok.encode(content), s["[/SYSTEM_PROMPT]"]]
        elif role == "user":
            seen_turn = True
            if first_user:
                if tools:
                    schema = json.dumps(tools, ensure_ascii=False, allow_nan=False)
                    ids += [s["[AVAILABLE_TOOLS]"], *tok.encode(schema), s["[/AVAILABLE_TOOLS]"]]
                settings = json.dumps({"reasoning_effort": effort})
                ids += [s["[MODEL_SETTINGS]"], *tok.encode(settings), s["[/MODEL_SETTINGS]"]]
                first_user = False
            ids.append(s["[INST]"])
            parts = content.split(image_placeholder) if image_placeholder else [content]
            for part in parts[:-1]:
                ids.extend(tok.encode(part))
                grid = next(images, None)
                if grid is None:
                    raise ValueError("missing image for placeholder")
                ids.extend(grid)
            ids += [*tok.encode(parts[-1]), s["[/INST]"]]
        elif role == "assistant" and seen_turn:
            ids.extend(tok.encode(content.rstrip(" ")))
            for call in message.get("tool_calls", []):
                fn = call["function"]
                args = json.dumps(fn["arguments"], ensure_ascii=False, allow_nan=False)
                ids += [s["[TOOL_CALLS]"], *tok.encode(fn["name"]), s["[ARGS]"], *tok.encode(args)]
            ids.append(tok.eos)
        elif role == "tool" and seen_turn:
            ids += [s["[TOOL_RESULTS]"], *tok.encode(content), s["[/TOOL_RESULTS]"]]
        else:
            raise ValueError("invalid message order for Mistral V15")
    if first_user or messages[-1]["role"] not in ("user", "tool"):
        raise ValueError("generation must follow a user or tool result")
    if next(images, None) is not None:
        raise ValueError("unused image")
    return ids


def make_call(tok, name_tokens, argument_tokens, allowed):
    name = tok.decode(name_tokens).strip()
    args = json.loads(tok.decode(argument_tokens))
    if name not in allowed or not isinstance(args, dict):
        raise ValueError("invalid or undeclared tool call")
    arguments = json.dumps(args, ensure_ascii=False, allow_nan=False)
    arguments.encode("utf-8")
    return {"id": "call_" + uuid.uuid4().hex[:24], "type": "function",
            "function": {"name": name, "arguments": arguments}}


def install_tool_support():
    from runtime_mlx.mistral5.session import NanoSession
    from runtime_mlx.mistral5.tokenizer import OutputParser, normalize_effort
    from runtime_mlx.server import RequestError, normalize_messages, request_tools

    prepare_base, run_base = NanoSession.prepare, NanoSession.run

    def prepare(self, req, *, gone=None):
        images = []
        messages = normalize_messages(req.get("messages"), images=images)
        tools, names = request_tools(req)
        history = any(m["role"] == "tool" or m.get("tool_calls") for m in messages)
        if not tools and not history:
            return prepare_base(self, req, gone=gone)
        try:
            effort = "low" if self.args.no_thinking else normalize_effort(
                req.get("reasoning_effort") or self.args.reasoning_effort)
            pixels = None
            if images:
                if self.model.vision is None or self.vision_config is None:
                    raise ValueError("vision companion is unavailable")
                from PIL import Image
                from runtime_mlx.mistral5.vision import prepare_image
                from runtime_mlx.vision_common import IMAGE_PLACEHOLDER

                layout = encode_messages(self.tok, messages, tools, effort,
                                         [(None,)] * len(images), IMAGE_PLACEHOLDER)
                spare = self.context - 1 - len(layout) - len(images)
                if spare < 0:
                    raise ValueError("images exceed the available context")
                budget = Image.MAX_IMAGE_PIXELS
                grids, pixels = [], []
                for source in images:
                    grid, image = prepare_image(source, self.vision_config,
                        public_only=req.get("_remote_image_client", False),
                        visual_budget=spare + 2, pixel_budget=budget)
                    spare -= len(grid) - 2
                    if budget is not None:
                        budget -= image.shape[-2] * image.shape[-1]
                    grids.append(grid)
                    pixels.append(image)
                ids = encode_messages(self.tok, messages, tools, effort, grids, IMAGE_PLACEHOLDER)
            else:
                ids = encode_messages(self.tok, messages, tools, effort)
        except (ValueError, KeyError) as exc:
            raise RequestError(400, str(exc)) from exc
        job = prepare_base(self, dict(req, messages=[{"role": "user", "content": ""}],
                                      tools=None, tool_choice=None), gone=gone)
        if len(ids) >= self.context:
            raise RequestError(400, "request exceeds context", "exceed_context_size_error")
        requested = req.get("max_completion_tokens") or req.get("max_tokens") or self.args.max_tokens
        job.update(ids=ids, image=pixels, max_tokens=min(self.context - len(ids), requested), tool_names=names)
        return job

    def run(self, job, emit, gone):
        if "tool_names" not in job:
            return run_base(self, job, emit, gone)
        options = dict(job)
        allowed = options.pop("tool_names")
        parser = OutputParser(self.tok)
        start, separator = self.tok.special["[TOOL_CALLS]"], self.tok.special["[ARGS]"]
        call, in_args, calls, count, finish = None, False, 0, 0, "length"
        with closing(self.tokens(**options)) as tokens:
            for count, token in enumerate(tokens, 1):
                if gone():
                    from runtime_mlx.server import ClientGone
                    raise ClientGone()
                if (token == start and not parser.thinking) or token == self.tok.eos:
                    if call is not None:
                        if not in_args:
                            raise ValueError("tool call missing arguments")
                        emit("tool", make_call(self.tok, *call, allowed))
                        calls += 1
                    call = [[], []] if token == start else None
                    in_args = False
                    if token == self.tok.eos:
                        finish = "tool_calls" if calls else "stop"
                        break
                elif call is not None:
                    if token == separator:
                        in_args = True
                    else:
                        call[int(in_args)].append(token)
                else:
                    for event in parser.feed(token):
                        emit(*event)
        for event in parser.feed(self.tok.eos):
            emit(*event)
        n = len(job["ids"])
        return {"prompt_tokens": n, "completion_tokens": count, "total_tokens": n + count,
                "prompt_tokens_details": {"cached_tokens": self.model.stats.cached_tokens},
                "completion_tokens_details": {"reasoning_tokens": parser.thinking_tokens}}, finish

    NanoSession.prepare, NanoSession.run = prepare, run
