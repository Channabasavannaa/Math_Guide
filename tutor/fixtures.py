"""The two scripted demo students used by offline mode (pure data, no imports)."""

FIXTURES = {
    "student_a": {
        "title": "Student A: bracket slip (gets it quickly)",
        "question": {"as_written": "Solve: 3(x − 2) = 2x + 4", "math": "3(x - 2) = 2x + 4"},
        "steps": [
            {"as_written": "3x − 2 = 2x + 4", "math": "3x - 2 = 2x + 4"},
            {"as_written": "3x − 2x = 4 + 2", "math": "3x - 2x = 4 + 2"},
            {"as_written": "x = 6", "math": "x = 6"},
        ],
        "reference": {
            "method": "Expand the bracket, collect x terms, collect numbers",
            "steps": [
                {"math": "3x - 6 = 2x + 4", "why": "multiply 3 into both terms of the bracket"},
                {"math": "3x - 2x = 4 + 6", "why": "move x terms left, numbers right"},
                {"math": "x = 10", "why": "simplify"},
            ],
            "final_answer": {"math": "x = 10", "text": "x is 10"},
            "concepts": ["distributive property", "transposition"],
        },
        "diagnose": {
            "error_type": "distribution",
            "what_went_wrong": "Multiplied 3 by x but not by -2 when opening 3(x - 2), giving -2 instead of -6.",
            "concept": "the distributive property: a(b − c) = ab − ac",
        },
        "hints": {
            2: "In step 1 you opened the bracket 3(x − 2). The 3 multiplied the x, but what else is inside that bracket? Did the 3 multiply that too?",
            3: "This is the **distributive property**: a(b − c) = ab − ac. The number outside multiplies *every* term inside the bracket, not just the first one.",
            4: "Here's the same move with different numbers: 5(y − 4) = 5·y − 5·4 = 5y − 20. Now do exactly that to 3(x − 2).",
            5: "The 3 has to multiply both terms: 3·x = 3x and 3·(−2) = −6. In your step 1 the 3 only reached the x, so −2 stayed −2. Your later steps were done correctly, they just started from that slipped line.",
        },
        "check": {"question_text": "Solve: 4(y − 3) = 2y + 6", "question_math": "4(y - 3) = 2y + 6", "answer_math": "y = 9"},
    },
    "student_b": {
        "title": "Student B: lost a root (stays confused)",
        "question": {"as_written": "Solve: x² = 5x", "math": "x^2 = 5x"},
        "steps": [
            {"as_written": "x × x = 5 × x", "math": "x * x = 5 * x"},
            {"as_written": "x = 5   (dividing both sides by x)", "math": "x = 5"},
        ],
        "reference": {
            "method": "Bring everything to one side and factorise",
            "steps": [
                {"math": "x^2 - 5x = 0", "why": "move 5x to the left"},
                {"math": "x(x - 5) = 0", "why": "take x common"},
                {"math": "x = 0 or x = 5", "why": "a product is zero when either factor is zero"},
            ],
            "final_answer": {"math": "x = 0 or x = 5", "text": "x is 0 or 5"},
            "concepts": ["factorisation", "zero product rule", "never divide by an expression that can be zero"],
        },
        "diagnose": {
            "error_type": "lost_solution",
            "what_went_wrong": "Divided both sides by x, which is only allowed if x is not zero, so the solution x = 0 was lost.",
            "concept": "never divide both sides by the variable; move everything to one side and factorise",
        },
        "hints": {
            2: "In step 2 you divided both sides by x. Is that allowed for every possible value of x? What happens if x itself is zero?",
            3: "**Concept:** dividing both sides by a variable quietly throws away the solution that makes that variable zero. For an equation like this, bring every term to one side so it equals 0, then factorise.",
            4: "Same idea, different numbers: y² = 3y  →  y² − 3y = 0  →  y(y − 3) = 0  →  y = 0 or y = 3. Notice we never divided by y. Try the same moves on your equation.",
            5: "Instead of dividing by x, move 5x to the left side. Dividing by x hid one of the solutions, the one where x itself is zero. Now take x common and finish it.",
        },
        "check": {"question_text": "Solve: y² = 7y", "question_math": "y^2 = 7y", "answer_math": "y = 0 or y = 7"},
        "restatements": ["x * x = 5 * x"],
    },
}
