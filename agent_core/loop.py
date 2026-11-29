"""에이전트 반복 실행. 모델이 도구를 부르면 실행해 결과를 돌려주고, 도구 호출이 없으면 끝낸다."""


def run(model, system, task, tool_specs, tool_funcs, max_steps=30):
    """{"reply": 마지막 답, "steps": [{"tool", "args", "result"}], "finished": bool}"""
    messages = [{"role": "user", "text": task}]
    steps = []
    for _ in range(max_steps):
        answer = model.complete(system, messages, tool_specs)
        messages.append(answer)
        calls = answer.get("tool_calls") or []
        if not calls:
            return {"reply": answer["text"], "steps": steps, "finished": True}
        results = []
        for c in calls:
            func = tool_funcs.get(c["name"])
            try:
                out = func(**c["args"]) if func else "알 수 없는 도구: %s" % c["name"]
            except Exception as e:  # 도구 오류는 모델에게 돌려줘 스스로 고치게 한다
                out = "도구 실행 오류: %s" % e
            out = str(out)
            steps.append({"tool": c["name"], "args": c["args"], "result": out})
            results.append({"id": c["id"], "name": c["name"], "content": out})
        messages.append({"role": "tool", "results": results})
    return {"reply": "최대 단계 수(%d)에 도달해 끝내지 못했습니다." % max_steps, "steps": steps, "finished": False}
