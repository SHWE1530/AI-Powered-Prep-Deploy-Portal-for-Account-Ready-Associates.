"""Sample assessment MCQs and mock interview questions for Java/Spring/Microservices."""

ASSESSMENT_QUESTIONS: list[dict] = [
    {
        "id": 1,
        "topic": "Java",
        "question": "Which Java collection guarantees unique elements and preserves insertion order?",
        "options": {
            "A": "HashSet",
            "B": "LinkedHashSet",
            "C": "ArrayList",
            "D": "PriorityQueue",
        },
        "correct_answer": "B",
        "explanation": "LinkedHashSet stores unique elements while maintaining insertion order.",
    },
    {
        "id": 2,
        "topic": "Spring Boot",
        "question": "Which annotation combines @Configuration, @EnableAutoConfiguration, and @ComponentScan in Spring Boot?",
        "options": {
            "A": "@RestController",
            "B": "@SpringBootApplication",
            "C": "@Service",
            "D": "@EnableWebMvc",
        },
        "correct_answer": "B",
        "explanation": "@SpringBootApplication is the entry-point annotation combining those three.",
    },
    {
        "id": 3,
        "topic": "REST API",
        "question": "Which HTTP status code is most appropriate when a POST request successfully creates a new resource?",
        "options": {
            "A": "200 OK",
            "B": "201 Created",
            "C": "204 No Content",
            "D": "400 Bad Request",
        },
        "correct_answer": "B",
        "explanation": "201 Created indicates that the request succeeded and a new resource was created.",
    },
    {
        "id": 4,
        "topic": "SQL",
        "question": "Which SQL clause is used to filter grouped rows after an aggregate function like COUNT()?",
        "options": {
            "A": "WHERE",
            "B": "ORDER BY",
            "C": "HAVING",
            "D": "DISTINCT",
        },
        "correct_answer": "C",
        "explanation": "HAVING filters groups created by GROUP BY, whereas WHERE filters individual rows before grouping.",
    },
    {
        "id": 5,
        "topic": "Microservices",
        "question": "What is the primary purpose of the Circuit Breaker pattern in a microservices architecture?",
        "options": {
            "A": "Encrypt database passwords",
            "B": "Prevent cascading failures when a downstream service is unresponsive",
            "C": "Compile Java bytecode faster",
            "D": "Replace SQL databases with flat files",
        },
        "correct_answer": "B",
        "explanation": "A Circuit Breaker stops calling a failing service temporarily to prevent cascading failures.",
    },
]

INTERVIEW_QUESTIONS: list[dict] = [
    {
        "id": 1,
        "topic": "Java",
        "question": "Explain the difference between an interface and an abstract class in Java, and when you would use each.",
        "expected_key_points": [
            "Multiple interface implementation vs single class inheritance",
            "State/fields vs constants and default methods",
            "Contract definition vs shared base implementation",
        ],
    },
    {
        "id": 2,
        "topic": "Spring Boot",
        "question": "How does Dependency Injection work in Spring Boot, and why is constructor injection recommended?",
        "expected_key_points": [
            "IoC container manages bean lifecycle",
            "Immutability with final fields and easier unit testing",
            "Clear required dependencies without field injection",
        ],
    },
    {
        "id": 3,
        "topic": "REST API",
        "question": "How do you design idempotent REST endpoints and handle validation errors cleanly?",
        "expected_key_points": [
            "GET, PUT, DELETE idempotency vs POST",
            "Consistent 4xx/5xx status codes and structured JSON error payloads",
            "Input validation before business logic",
        ],
    },
    {
        "id": 4,
        "topic": "SQL",
        "question": "When would you add an index to a SQL table, and what trade-offs does indexing introduce?",
        "expected_key_points": [
            "Speeds up SELECT/WHERE/JOIN lookups",
            "Slows down INSERT/UPDATE/DELETE writes",
            "Consumes additional storage",
        ],
    },
    {
        "id": 5,
        "topic": "Microservices",
        "question": "How do microservices communicate with each other, and how do you handle partial failures?",
        "expected_key_points": [
            "Synchronous REST/gRPC vs asynchronous messaging (Kafka/RabbitMQ)",
            "Timeouts, retries with backoff, circuit breakers",
            "Centralized logging and correlation IDs",
        ],
    },
]


def get_public_assessment_questions(topic: str | None = None) -> list[dict]:
    """Return assessment questions without revealing correct answers."""
    questions = ASSESSMENT_QUESTIONS
    if topic:
        topic_lower = topic.strip().lower()
        questions = [q for q in questions if q["topic"].lower() == topic_lower]

    return [
        {
            "id": q["id"],
            "topic": q["topic"],
            "question": q["question"],
            "options": q["options"],
        }
        for q in questions
    ]


def evaluate_assessment(answers: dict | list) -> dict:
    """Grade submitted MCQ answers and return score breakdown."""
    normalized_answers: dict[int, str] = {}

    if isinstance(answers, dict):
        for key, value in answers.items():
            normalized_answers[int(key)] = str(value).strip().upper()
    elif isinstance(answers, list):
        for item in answers:
            if isinstance(item, dict) and "question_id" in item and "answer" in item:
                normalized_answers[int(item["question_id"])] = (
                    str(item["answer"]).strip().upper()
                )
    else:
        raise ValueError("answers must be a JSON object or a list of {question_id, answer}")

    total_questions = len(ASSESSMENT_QUESTIONS)
    correct_count = 0
    results: list[dict] = []

    for question in ASSESSMENT_QUESTIONS:
        qid = question["id"]
        submitted = normalized_answers.get(qid)
        is_correct = submitted == question["correct_answer"]
        if is_correct:
            correct_count += 1

        results.append(
            {
                "question_id": qid,
                "topic": question["topic"],
                "submitted_answer": submitted,
                "correct_answer": question["correct_answer"],
                "is_correct": is_correct,
            }
        )

    score = round((correct_count / total_questions) * 100, 2) if total_questions else 0.0

    return {
        "total_questions": total_questions,
        "correct_answers": correct_count,
        "score": score,
        "results": results,
    }


def get_interview_questions(topic: str | None = None) -> list[dict]:
    """Return mock interview questions, optionally filtered by topic."""
    if not topic:
        return INTERVIEW_QUESTIONS
    topic_lower = topic.strip().lower()
    return [q for q in INTERVIEW_QUESTIONS if q["topic"].lower() == topic_lower]


def evaluate_interview(responses: list[dict]) -> dict:
    """Validate and average trainer scores for mock interview responses."""
    if not isinstance(responses, list) or len(responses) == 0:
        raise ValueError("responses must be a non-empty list")

    validated_responses: list[dict] = []
    total_score = 0.0

    for item in responses:
        if not isinstance(item, dict):
            raise ValueError("Each response must be a JSON object")
        if "question_id" not in item or "answer" not in item or "trainer_score" not in item:
            raise ValueError("Each response must include question_id, answer, and trainer_score")

        trainer_score = float(item["trainer_score"])
        if trainer_score < 0 or trainer_score > 100:
            raise ValueError("trainer_score must be between 0 and 100")

        validated_responses.append(
            {
                "question_id": int(item["question_id"]),
                "answer": str(item["answer"]),
                "trainer_score": round(trainer_score, 2),
            }
        )
        total_score += trainer_score

    overall_score = round(total_score / len(validated_responses), 2)

    return {
        "responses": validated_responses,
        "score": overall_score,
    }
