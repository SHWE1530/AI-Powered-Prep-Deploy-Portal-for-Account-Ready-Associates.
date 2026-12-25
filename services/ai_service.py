import json
import re
import time
import requests
from flask import current_app


class AIServiceError(Exception):
    """Base exception for AI provider failures."""

    http_status = 502
    retryable = False


class AIConfigError(AIServiceError):
    """Invalid API key, authentication failure, or missing required input."""

    http_status = 401
    retryable = False


class AIRateLimitError(AIServiceError):
    """Rate limit or quota exceeded."""

    http_status = 429
    retryable = True


class AITimeoutError(AIServiceError):
    """Request to AI provider timed out."""

    http_status = 504
    retryable = True


class AIProviderOverloadError(AIServiceError):
    """Temporary AI provider overload or 5xx outage."""

    http_status = 503
    retryable = True


class AIResponseFormatError(AIServiceError):
    """AI returned malformed JSON or an unexpected structure."""

    http_status = 502
    retryable = False


def _extract_json(text: str) -> dict | list:
    """Extract JSON object or array from LLM response text."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AIResponseFormatError(
            "AI returned an invalid JSON response. Please try again."
        ) from exc


def _classify_exception(exc: Exception, provider_name: str) -> AIServiceError:
    """Map provider/network exceptions to specific, user-safe AIServiceError subclasses."""
    if isinstance(exc, AIServiceError):
        return exc

    msg = str(exc).lower()
    if isinstance(exc, (TimeoutError, requests.exceptions.Timeout)):
        return AITimeoutError(
            f"{provider_name} request timed out. Please try again."
        )

    status_code = getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )

    if status_code in (401, 403) or "api key" in msg or "unauthorized" in msg or "invalid_api_key" in msg or "permission_denied" in msg:
        return AIConfigError(
            f"{provider_name} authentication failed. Please verify your API key configuration."
        )
    if status_code == 429 or "rate limit" in msg or "quota" in msg or "resource_exhausted" in msg or "429" in msg:
        return AIRateLimitError(
            f"{provider_name} rate limit or quota exceeded. Please wait a moment and retry."
        )
    if status_code in (500, 502, 503, 504) or "overload" in msg or "unavailable" in msg or "503" in msg:
        return AIProviderOverloadError(
            f"{provider_name} is temporarily unavailable. Please try again shortly."
        )
    if isinstance(exc, requests.exceptions.RequestException):
        return AIProviderOverloadError(
            f"Network error while contacting {provider_name}. Please check connectivity and retry."
        )
    return AIServiceError(
        f"{provider_name} failed to process the request. Please retry."
    )


class AIService:
    """AI integration layer using Gemini API (default) or OpenAI-compatible API."""

    def _run_with_retry(self, fn, provider_name: str):
        max_retries = max(0, int(current_app.config.get("AI_MAX_RETRIES", 2)))
        last_err = None
        for attempt in range(max_retries + 1):
            try:
                return fn()
            except Exception as exc:
                classified = _classify_exception(exc, provider_name)
                last_err = classified
                current_app.logger.error(
                    "AI provider=%s attempt=%d/%d error_type=%s detail=%s",
                    provider_name,
                    attempt + 1,
                    max_retries + 1,
                    type(classified).__name__,
                    str(exc),
                )
                if not classified.retryable or attempt >= max_retries:
                    raise classified
                time.sleep(min(2.0, 0.5 * (attempt + 1)))
        raise last_err

    def _call_llm_json(self, prompt: str) -> tuple[dict | list | None, str]:
        gemini_key = current_app.config.get("GEMINI_API_KEY", "")
        openai_key = current_app.config.get("OPENAI_API_KEY", "")
        timeout_sec = int(current_app.config.get("AI_TIMEOUT_SECONDS", 25))

        if gemini_key:
            model = current_app.config.get("GEMINI_MODEL", "gemini-2.5-flash")

            def _call_gemini():
                from google import genai
                from google.genai import types

                client = genai.Client(
                    api_key=gemini_key,
                    http_options=types.HttpOptions(timeout=timeout_sec * 1000),
                )
                response = client.models.generate_content(
                    model=model,
                    contents=prompt + "\n\nRespond ONLY with valid JSON. No markdown prose.",
                )
                if not response or not response.text:
                    raise AIResponseFormatError("Gemini returned an empty response.")
                return _extract_json(response.text)

            return self._run_with_retry(_call_gemini, "Gemini"), f"gemini ({model})"

        if openai_key:
            base_url = current_app.config.get(
                "OPENAI_BASE_URL", "https://api.openai.com/v1"
            ).rstrip("/")
            model = current_app.config.get("OPENAI_MODEL", "gpt-4o-mini")

            def _call_openai():
                resp = requests.post(
                    f"{base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {openai_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [
                            {
                                "role": "system",
                                "content": "You are a technical mentor AI. Respond ONLY with valid JSON.",
                            },
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.4,
                    },
                    timeout=timeout_sec,
                )
                if resp.status_code >= 400:
                    err = requests.HTTPError(f"HTTP {resp.status_code}")
                    err.response = resp
                    raise err
                content = resp.json()["choices"][0]["message"]["content"]
                return _extract_json(content)

            return self._run_with_retry(_call_openai, "OpenAI"), f"openai ({model})"

        return None, "demo-fallback"

    def _call_llm_text(self, prompt: str) -> tuple[str | None, str]:
        gemini_key = current_app.config.get("GEMINI_API_KEY", "")
        openai_key = current_app.config.get("OPENAI_API_KEY", "")
        timeout_sec = int(current_app.config.get("AI_TIMEOUT_SECONDS", 25))

        if gemini_key:
            model = current_app.config.get("GEMINI_MODEL", "gemini-2.5-flash")

            def _call_gemini_text():
                from google import genai
                from google.genai import types

                client = genai.Client(
                    api_key=gemini_key,
                    http_options=types.HttpOptions(timeout=timeout_sec * 1000),
                )
                response = client.models.generate_content(model=model, contents=prompt)
                if not response or not response.text:
                    raise AIResponseFormatError("Gemini returned an empty response.")
                return response.text.strip()

            return self._run_with_retry(_call_gemini_text, "Gemini"), f"gemini ({model})"

        if openai_key:
            base_url = current_app.config.get(
                "OPENAI_BASE_URL", "https://api.openai.com/v1"
            ).rstrip("/")
            model = current_app.config.get("OPENAI_MODEL", "gpt-4o-mini")

            def _call_openai_text():
                resp = requests.post(
                    f"{base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {openai_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.5,
                    },
                    timeout=timeout_sec,
                )
                if resp.status_code >= 400:
                    err = requests.HTTPError(f"HTTP {resp.status_code}")
                    err.response = resp
                    raise err
                return resp.json()["choices"][0]["message"]["content"].strip()

            return self._run_with_retry(_call_openai_text, "OpenAI"), f"openai ({model})"

        return None, "demo-fallback"

    def generate_learning_plan(
        self,
        account_name: str,
        required_techs: list[str],
        competencies: str,
        missing_skills: list[str],
        current_skills: list[str],
        interview_standards: str = "",
    ) -> dict:
        if not account_name:
            raise AIConfigError("Target client account name is required.")
        target_skills = missing_skills if missing_skills else (required_techs or ["Core Engineering"])
        prompt = (
            f"Create a personalized technical learning plan for an associate preparing for client account '{account_name}'.\n"
            f"Current skills: {current_skills}\n"
            f"Required technologies: {required_techs}\n"
            f"Missing skills to prioritize: {target_skills}\n"
            f"Account competencies: {competencies}\n"
            f"Interview standards: {interview_standards}\n"
            "Return a JSON object with keys:\n"
            '  "summary": string (2-3 sentences),\n'
            '  "modules": list of objects with keys "skill", "focus_area", "key_concepts" (list of 3 strings), "practice_task" (string), "estimated_hours" (number).'
        )

        parsed, provider = self._call_llm_json(prompt)
        if parsed is not None:
            if not isinstance(parsed, dict) or not isinstance(parsed.get("modules"), list):
                raise AIResponseFormatError("AI learning plan response missing 'modules' list.")
            return {"provider": provider, **parsed}

        modules = [
            {
                "skill": skill,
                "focus_area": f"Production {skill} patterns for {account_name}",
                "key_concepts": [
                    f"Core architecture & idioms in {skill}",
                    f"Error handling, testing, and debugging in {skill}",
                    f"Integrating {skill} with {account_name} services",
                ],
                "practice_task": f"Build a small end-to-end {skill} module aligned with {account_name} standards and write unit tests.",
                "estimated_hours": 3,
            }
            for skill in target_skills
        ]
        summary = (
            f"Targeted prep plan for {account_name} focusing on {len(target_skills)} priority skill(s): "
            f"{', '.join(target_skills)}. Complete each hands-on task before attempting the technical assessment."
        )
        return {"provider": provider, "summary": summary, "modules": modules}

    def generate_assessment_questions(
        self,
        account_name: str,
        required_techs: list[str],
        missing_skills: list[str],
        competencies: str = "",
    ) -> dict:
        if not account_name:
            raise AIConfigError("Target client account name is required.")
        focus_topics = missing_skills if missing_skills else (required_techs or ["Java"])
        prompt = (
            f"Generate 5 multiple-choice technical assessment questions for client account '{account_name}'.\n"
            f"Technologies: {required_techs}. Priority focus: {focus_topics}. Competencies: {competencies}.\n"
            "Return a JSON object with key 'questions', a list of 5 objects each having:\n"
            '  "id" (1..5), "topic" (string), "question" (string), '
            '  "options" (object with keys "A", "B", "C", "D"), '
            '  "correct_answer" ("A"|"B"|"C"|"D"), "explanation" (string).'
        )

        parsed, provider = self._call_llm_json(prompt)
        if parsed is not None:
            if not isinstance(parsed, dict) or not isinstance(parsed.get("questions"), list) or not parsed["questions"]:
                raise AIResponseFormatError("AI assessment response missing valid 'questions' list.")
            return {"provider": provider, "questions": parsed["questions"][:5]}

        topics = (focus_topics + required_techs)[:5] or ["Java", "Spring Boot", "REST API", "SQL", "Microservices"]
        bank = [
            {
                "id": 1,
                "topic": topics[0],
                "question": f"[{account_name}] Which Java collection guarantees unique elements while preserving insertion order?",
                "options": {"A": "HashSet", "B": "LinkedHashSet", "C": "ArrayList", "D": "PriorityQueue"},
                "correct_answer": "B",
                "explanation": "LinkedHashSet maintains insertion order with unique elements.",
            },
            {
                "id": 2,
                "topic": topics[1 % len(topics)],
                "question": f"[{account_name}] Why is constructor injection preferred over field injection in Spring Boot services?",
                "options": {
                    "A": "It skips dependency validation",
                    "B": "It enables immutability and easier unit testing without reflection",
                    "C": "It disables auto-configuration",
                    "D": "It forces prototype scope",
                },
                "correct_answer": "B",
                "explanation": "Constructor injection makes required dependencies explicit and testable.",
            },
            {
                "id": 3,
                "topic": topics[2 % len(topics)],
                "question": f"[{account_name}] Which HTTP status code best represents a newly created resource from a POST endpoint?",
                "options": {"A": "200 OK", "B": "201 Created", "C": "204 No Content", "D": "409 Conflict"},
                "correct_answer": "B",
                "explanation": "201 Created indicates successful resource creation.",
            },
            {
                "id": 4,
                "topic": topics[3 % len(topics)],
                "question": f"[{account_name}] Which SQL clause filters grouped results after an aggregate function like COUNT()?",
                "options": {"A": "WHERE", "B": "ORDER BY", "C": "HAVING", "D": "LIMIT"},
                "correct_answer": "C",
                "explanation": "HAVING filters aggregated groups after GROUP BY.",
            },
            {
                "id": 5,
                "topic": topics[4 % len(topics)],
                "question": f"[{account_name}] What problem does the Circuit Breaker pattern solve in distributed systems?",
                "options": {
                    "A": "Database schema migration",
                    "B": "Preventing cascading failures when a downstream service is unhealthy",
                    "C": "Static asset compression",
                    "D": "TLS certificate renewal",
                },
                "correct_answer": "B",
                "explanation": "Circuit Breakers fail fast when downstream services are degraded.",
            },
        ]
        return {"provider": provider, "questions": bank}

    def generate_assessment_feedback(
        self, account_name: str, score: float, pass_mark: float, weak_topics: list[str]
    ) -> dict:
        prompt = (
            f"An associate scored {score}% (pass mark {pass_mark}%) on an assessment for '{account_name}'.\n"
            f"Weak topics: {weak_topics}.\n"
            "Write 2-3 concise sentences of constructive feedback and next-step study advice."
        )
        text, provider = self._call_llm_text(prompt)
        if text:
            return {"provider": provider, "feedback": text}

        if score >= pass_mark:
            fb = (
                f"Strong performance ({score}% >= {pass_mark}% pass mark) for {account_name}. "
                + (
                    f"Review {', '.join(weak_topics)} briefly before your mock interview."
                    if weak_topics
                    else "You are well-prepared for the trainer-led mock interview."
                )
            )
        else:
            fb = (
                f"Score {score}% is below the {pass_mark}% pass mark for {account_name}. "
                f"Focus on {', '.join(weak_topics) if weak_topics else 'core account technologies'} "
                "using your AI Learning Plan and retake the assessment."
            )
        return {"provider": provider, "feedback": fb}

    def generate_interview_questions(
        self,
        account_name: str,
        required_techs: list[str],
        interview_standards: str,
        missing_skills: list[str],
        current_skills: list[str] | None = None,
        competencies: str = "",
    ) -> dict:
        if not account_name:
            raise AIConfigError("Target client account name is required.")
        prompt = (
            f"Generate 4 technical mock interview questions for a trainer evaluating an associate for '{account_name}'.\n"
            f"Required technologies: {required_techs}. Associate skills: {current_skills or []}. Missing skills: {missing_skills}.\n"
            f"Competencies: {competencies}. Interview standards: {interview_standards}\n"
            "Return a JSON object with key 'questions', a list of 4 objects each having:\n"
            '  "id" (1..4), "topic" (string), "difficulty" ("Medium"|"Hard"), "question" (string), "expected_key_points" (list of 3 strings).'
        )

        parsed, provider = self._call_llm_json(prompt)
        if parsed is not None:
            if not isinstance(parsed, dict) or not isinstance(parsed.get("questions"), list) or not parsed["questions"]:
                raise AIResponseFormatError("AI mock interview response missing valid 'questions' list.")
            validated = []
            for idx, q in enumerate(parsed["questions"][:5], start=1):
                if not isinstance(q, dict) or not str(q.get("question", "")).strip():
                    raise AIResponseFormatError("AI mock interview question item is malformed.")
                validated.append(
                    {
                        "id": q.get("id", idx),
                        "topic": str(q.get("topic", "General")),
                        "difficulty": str(q.get("difficulty", "Medium")),
                        "question": str(q["question"]).strip(),
                        "expected_key_points": q.get("expected_key_points", []),
                    }
                )
            return {"provider": provider, "questions": validated}

        topics = []
        for t in (missing_skills or []) + (required_techs or []):
            if t not in topics:
                topics.append(t)
        topics = topics[:4] or ["Java", "Spring Boot", "REST API", "SQL"]

        questions = [
            {
                "id": idx + 1,
                "topic": topic,
                "difficulty": "Hard" if topic in (missing_skills or []) else "Medium",
                "question": f"[{account_name}] How would you design, test, and troubleshoot a production component using {topic}?",
                "expected_key_points": [
                    f"Clear architectural reasoning using {topic}",
                    "Edge-case handling, performance, and reliability trade-offs",
                    "Testing and observability strategy",
                ],
            }
            for idx, topic in enumerate(topics)
        ]
        return {"provider": provider, "questions": questions}

    def generate_interview_feedback(
        self,
        account_name: str,
        score: float | None,
        pass_mark: float,
        responses: list[dict],
        trainer_notes: str,
    ) -> dict:
        prompt = (
            f"Evaluate a mock interview for '{account_name}'. Pass mark: {pass_mark}%. Trainer score: {score}.\n"
            f"Trainer notes: {trainer_notes}\n"
            f"Responses: {json.dumps(responses)}\n"
            "Return a JSON object with keys: 'feedback' (2-3 concise actionable sentences) and 'ai_suggested_score' (number 0-100)."
        )
        parsed, provider = self._call_llm_json(prompt)
        if parsed is not None:
            if not isinstance(parsed, dict) or "feedback" not in parsed:
                raise AIResponseFormatError("AI interview feedback response missing 'feedback' field.")
            return {
                "provider": provider,
                "feedback": str(parsed["feedback"]),
                "ai_suggested_score": float(parsed.get("ai_suggested_score", score or 70.0)),
            }

        answered_count = sum(1 for r in responses if str(r.get("answer", "")).strip())
        suggested = score if score is not None else min(100.0, round(60.0 + answered_count * 8.0, 2))
        status_text = (
            f"Meets the {pass_mark}% interview standard for {account_name}."
            if suggested >= pass_mark
            else f"Below the {pass_mark}% interview standard for {account_name}."
        )
        fb = (
            f"AI Assessment Summary for {account_name}: {status_text} "
            f"Associate addressed {answered_count} question(s). "
            "Focus on explaining concrete production trade-offs, error handling, and testing depth."
        )
        return {"provider": provider, "feedback": fb, "ai_suggested_score": suggested}


ai_service = AIService()
