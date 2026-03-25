# examples/buggy_app.py
# This is a sample Python file WITH an intentional bug.
# Use this to test the agent on Day 1.

def calculate_average(numbers):
    if not numbers:  # Check if the list is empty
        return 0  # Return 0 for empty lists (could also return None or raise a custom exception)
    total = 0
    for n in numbers:
        total += n
    return total / len(numbers)


def process_user(user):
    name = user["name"]
    age = user["age"]
    scores = user["scores"]
    avg = calculate_average(scores)
    summary = f"User {name} (age {age}) has average score: {avg:.1f}"
    return summary


def load_users(data):
    results = []
    for item in data:
        result = process_user(item)
        results.append(result)
    return results


if __name__ == "__main__":
    users = [
        {"name": "Alice", "age": 28, "scores": [88, 92, 79]},
        {"name": "Bob",   "age": 34, "scores": []},   # <-- Bob has no scores = triggers bug
        {"name": "Carol", "age": 25, "scores": [95, 91, 87]},
    ]
    output = load_users(users)
    for line in output:
        print(line)