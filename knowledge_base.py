import re

KNOWLEDGE_BASE = {
    "dijkstra": {
        "complexity": "O((V + E) log V)",
        "ELI5": "• Shortest path from one node to all others in a non-negative weighted graph (GPS checking closest junction).",
        "Trace": "1. Start A=0\n2. Pop min node\n3. Relax neighbors if shorter\n4. Repeat until done.",
        "Quiz": "1. Why no negative edges? 2. Best heap? 3. Unweighted alternative?",
    },
    "a*": {
        "complexity": "O(E) worst-case (heuristic-dependent)",
        "ELI5": "• Shortest path using f(n) = g(n) + h(n) (actual cost + heuristic estimate).",
        "Trace": "1. Push start f=g+h\n2. Pop lowest f(n)\n3. Relax neighbors\n4. Stop when goal pops.",
        "Quiz": "1. Admissible heuristic? 2. When A* = Dijkstra? 3. Open-set structure?",
    },
    "deadlock": {
        "complexity": "Coffman conditions",
        "ELI5": "• Processes wait on each other forever in a cycle.",
        "Trace": "P1 holds R1 waits R2; P2 holds R2 waits R1 -> cycle.",
        "Quiz": "1. Main prevention? 2. Recovery option?",
    },
    "bfs": {
        "complexity": "O(V + E)",
        "ELI5": "• Level-by-level graph traversal using a FIFO queue.",
        "Trace": "Queue [A] -> pop A, push B,C -> pop B, push D.",
        "Quiz": "1. Shortest path in unweighted graph? 2. Queue vs stack?",
    },
    "big o": {
        "complexity": "Asymptotic upper bound",
        "ELI5": "• Upper-bound growth rate of time or space as input size n grows.",
        "Trace": "1. Count dominant ops\n2. Drop constants/lower terms\n3. Classify O(1), O(log n), O(n), O(n^2).",
        "Quiz": "1. Worst vs average? 2. Recursion stack space? 3. Amortized example?",
    },
    "binary search": {
        "complexity": "O(log n)",
        "ELI5": "• Halves a sorted search space each step.",
        "Trace": "1. mid=(lo+hi)//2\n2. Match -> return\n3. Narrow lo or hi.",
        "Quiz": "1. Precondition? 2. Overflow-safe mid?",
    },
    "sql join": {
        "complexity": "Depends on join algorithm",
        "ELI5": "• Combines rows from two tables using a matching key.",
        "Trace": "1. Match keys\n2. Keep unmatched rows per INNER/LEFT/RIGHT/FULL\n3. Project columns.",
        "Quiz": "1. INNER vs LEFT? 2. Duplicate cause?",
    },
}


def generate_explanation(topic, mode):
    low = topic.lower()
    key = "a*" if "a star" in low else next((k for k in KNOWLEDGE_BASE if k in low), None)
    if key:
        entry = KNOWLEDGE_BASE[key]
        return entry.get(mode, entry["ELI5"]), "cs-knowledge-base"

    tokens = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", topic) if len(w) > 3][:4]
    focus = ", ".join(tokens) if tokens else topic
    if mode == "Trace":
        return f"1. Parse ({focus})\n2. Init state\n3. Transition & check edge cases\n4. Return", "rule-analyzer"
    if mode == "Quiz":
        return f"1. Define {focus}. 2. Time/space complexity? 3. Edge case?", "rule-analyzer"
    return f"Summary for {focus}: inputs, state transitions, and termination checks.", "rule-analyzer"