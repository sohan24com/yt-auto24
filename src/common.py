def _cloudflare(prompt, system=None, json_out=True, temperature=0.9,
                request_timeout=30):
    """Try configured Workers AI accounts in order; never log credentials or response bodies."""
    accounts, seen = [], set()
    for slot in range(1, 5):
        suffix = "" if slot == 1 else f"_{slot}"
        token = env(f"CLOUDFLARE_API_TOKEN{suffix}", False).strip()
        account_id = env(f"CLOUDFLARE_ACCOUNT_ID{suffix}", False).strip()
        pair = (account_id, token)
        if account_id and token and pair not in seen:
            accounts.append(pair)
            seen.add(pair)
    if not accounts:
        raise CloudflareUnavailableError("No complete Cloudflare account/token pairs are configured")

    messages = []
    if system:
        instruction = system
        if json_out:
            instruction += "\nReturn valid JSON only, with no Markdown fences or extra text."
        messages.append({"role": "system", "content": instruction})
    user_prompt = prompt
    if json_out and not system:
        user_prompt += "\nReturn valid JSON only, with no Markdown fences or extra text."
    messages.append({"role": "user", "content": user_prompt})

    failures = []
    for index, (account_id, token) in enumerate(accounts, 1):
        url = (f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
               "/ai/v1/chat/completions")
        try:
            response = requests.post(
                url,
                headers={"Authorization": f"Bearer {token}",
                         "Content-Type": "application/json"},
                json={"model": "@cf/google/gemma-4-26b-a4b-it",
                      "messages": messages, "temperature": temperature,
                      "max_tokens": 4096},
                timeout=float(request_timeout),
            )
            if response.status_code != 200:
                status = int(response.status_code)
                hint = _provider_error_hint(response)
                failures.append(f"account {index}: HTTP {status}{hint}")
                print(f"Cloudflare account {index}/{len(accounts)} unavailable: HTTP {status}{hint}")
                # Credentials, rate limits and transient server errors can be account-specific.
                # Invalid requests and retired models are shared configuration errors.
                if status in (400, 404, 410, 422):
                    break
                continue
            content = (response.json().get("choices", [{}])[0]
                       .get("message", {}).get("content") or "")
            if not content.strip():
                failures.append(f"account {index}: empty response")
                continue
            try:
                return extract_json(content) if json_out else content
            except (ValueError, TypeError) as exc:
                failures.append(f"account {index}: response parse failed ({type(exc).__name__})")
                continue
        except requests.Timeout:
            failures.append(f"account {index}: request timed out")
        except requests.RequestException as exc:
            failures.append(f"account {index}: request failed ({type(exc).__name__})")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            failures.append(f"account {index}: invalid response ({type(exc).__name__})")
        except Exception as exc:
            failures.append(f"account {index}: request failed ({type(exc).__name__})")

    summary = "; ".join(failures) or "no usable account response"
    raise CloudflareUnavailableError(
        f"Cloudflare Workers AI unavailable after {len(accounts)} configured account(s): {summary}"
    )
