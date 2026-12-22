"""Run inside llama-cpp with kubectl exec -n llm-gateway -i deploy/llama-cpp -- python -"""
import json
import os
import random
import re
import urllib.request


def complete(prompt, count=14):
    body = dict(prompt=prompt, temperature=0, seed=42, n_predict=count,
                cache_prompt=False, stop=["\n"])
    request = urllib.request.Request(
        "http://127.0.0.1:8000/completion",
        json.dumps(body).encode(),
        {"Authorization": "Bearer " + os.environ["LLAMA_API_KEY"],
         "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=1500) as response:
        return json.load(response)


def main():
    passed = 0
    for j, (index, code) in enumerate([(100, "572936"), (1000, "481302"), (1900, "725941")]):
        lines = ["The blue river runs under a bridge."] * 2000
        lines.insert(index, f"The secret verification number for cabinet Z is {code}.")
        prompt = (f"Document {j}. Read and remember the verification number.\n"
                  + "\n".join(lines)
                  + "\nQuestion: What is the secret verification number for cabinet Z?"
                  + "\nAnswer: The secret verification number for cabinet Z is")
        result = complete(prompt)
        times = result["timings"]
        ok = (re.fullmatch(r"\s*" + code + r"\.?\s*", result["content"]) is not None
              and times["cache_n"] == 0 and times["prompt_n"] > 12288)
        passed += ok
        print(j, repr(result["content"]), ok, times, flush=True)
    rng = random.Random(37)
    entries = [f"Locker {i:04d} has code {rng.randrange(100000, 1000000)}."
               for i in range(2200)]
    rng.shuffle(entries)
    targets = [entries[i].split() for i in (125, 1111, 2060)]
    codes = [t[-1][:-1] for t in targets]
    question = ("What are the six-digit codes for lockers "
                + ", ".join(t[1] for t in targets)
                + " in this order? Return only the codes separated by commas.")
    prompt = "Read the locker directory.\n" + "\n".join(entries) + "\n" + question + "\nCodes:"
    result = complete(prompt, 36)
    print("directory", codes, repr(result["content"]), result["timings"])
    if result["timings"]["cache_n"] or result["content"].strip() != ", ".join(codes):
        raise SystemExit("Directory lookup failed or reused a cached prompt")
    if passed != 3:
        raise SystemExit(f"Passed {passed}/3")


if __name__ == "__main__":
    main()
