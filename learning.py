"""Rule-based quick learning recommendation engine for missing skills."""

LEARNING_CATALOG: dict[str, list[dict[str, str]]] = {
    "java": [
        {
            "title": "Java OOP, Collections & Streams Crash Course",
            "provider": "Oracle Dev.java",
            "format": "Interactive Guide",
            "estimated_hours": "4",
            "url": "https://dev.java/learn/",
        },
        {
            "title": "Effective Java Exception Handling & Concurrency",
            "provider": "Baeldung",
            "format": "Tutorial",
            "estimated_hours": "2",
            "url": "https://www.baeldung.com/java-concurrency",
        },
    ],
    "spring boot": [
        {
            "title": "Building Your First Spring Boot REST Service",
            "provider": "Spring Guides",
            "format": "Hands-on Lab",
            "estimated_hours": "3",
            "url": "https://spring.io/guides/gs/rest-service/",
        },
        {
            "title": "Spring Data JPA & Dependency Injection Essentials",
            "provider": "Spring Academy",
            "format": "Course",
            "estimated_hours": "4",
            "url": "https://spring.academy/courses",
        },
    ],
    "rest api": [
        {
            "title": "RESTful API Design, HTTP Methods & Status Codes",
            "provider": "RESTfulAPI.net",
            "format": "Reference Guide",
            "estimated_hours": "2",
            "url": "https://restfulapi.net/",
        },
        {
            "title": "API Error Handling & OpenAPI Documentation",
            "provider": "Swagger Docs",
            "format": "Documentation",
            "estimated_hours": "2",
            "url": "https://swagger.io/docs/",
        },
    ],
    "sql": [
        {
            "title": "SQL Joins, Subqueries & Aggregations Practice",
            "provider": "SQLBolt",
            "format": "Interactive Exercises",
            "estimated_hours": "3",
            "url": "https://sqlbolt.com/",
        },
        {
            "title": "Database Indexing & Transaction Isolation Basics",
            "provider": "Use The Index, Luke",
            "format": "Guide",
            "estimated_hours": "2",
            "url": "https://use-the-index-luke.com/",
        },
    ],
    "microservices": [
        {
            "title": "Microservices Patterns: API Gateway & Circuit Breaker",
            "provider": "Microservices.io",
            "format": "Architecture Guide",
            "estimated_hours": "3",
            "url": "https://microservices.io/patterns/index.html",
        },
        {
            "title": "Spring Cloud Microservices Quickstart",
            "provider": "Spring.io",
            "format": "Hands-on Lab",
            "estimated_hours": "4",
            "url": "https://spring.io/microservices",
        },
    ],
}


def recommend_learning(missing_skills: list[str]) -> list[dict]:
    """Return rule-based learning resources for each missing skill."""
    recommendations: list[dict] = []

    for skill in missing_skills:
        normalized = skill.strip().lower()
        resources = LEARNING_CATALOG.get(normalized)

        if resources is None:
            resources = [
                {
                    "title": f"{skill} Official Documentation & Quickstart",
                    "provider": "Self-Paced",
                    "format": "Documentation + Mini Project",
                    "estimated_hours": "3",
                    "url": "https://roadmap.sh/",
                }
            ]

        recommendations.append(
            {
                "skill": skill,
                "priority": "High",
                "resources": resources,
            }
        )

    return recommendations
