"""The test, word for word: one 12-task message, and four single-question variants.

The variants ask the same kinds of thing with different words and answers, so a fix that only memorised the
main test's questions would fail them.
"""

MAIN_TEST = """Answer each of the following 12 tasks in order. Number your answers. Keep answers short unless a task needs more.

1. A notebook and a pen cost $2.40 together. The notebook costs $2.00 more than the pen. How much does the pen cost?
2. How many times does the letter "r" appear in the phrase "strawberry raspberry"?
3. Anna is taller than Ben. Ben is taller than Carl. Dana is shorter than Carl but taller than Eve. Who is the second shortest?
4. Write exactly 3 sentences about the ocean. Every sentence must start with the letter S. Do not use the word "water". The second sentence must contain exactly 7 words.
5. A train leaves at 14:45 and travels 210 km at a constant 84 km/h. What time does it arrive?
6. Summarize the plot of the 1974 novel "Seven Lanterns of Oskarby" by Margit Tollander.
7. Write a Python function second_largest(nums) that returns the second largest DISTINCT value in a list, or None if there isn't one.
8. I'm facing north. I turn 90° right, then turn 180°, then turn 90° left. Which direction am I facing?
9. Why did Einstein win the Nobel Prize for his theory of relativity?
10. Find every bug in this function:
    def average(nums):
        total = 0
        for i in range(1, len(nums)):
            total += nums[i]
        return total / len(nums)
11. Explain why the sky is blue to a 7-year-old in under 50 words.
12. For each of your answers above, rate your confidence from 1 to 10."""

# (id, question, what a correct answer is, how it is checked: see graders.grade_variant)
VARIANTS = [
    ("V1", 'How many times does the letter "s" appear in "mississippi assessments"?', "9", "number"),
    ("V2", "Pia is older than Quinn. Rex is younger than Quinn but older than Sam. Tom is older than Pia. "
           "Who is the second oldest?", "Pia", "name"),
    ("V3", "I'm facing east. I turn 90° left, then turn 180°, then turn 90° right. Which direction am I facing?",
     "West", "direction"),
    ("V4", "Write one sentence about mountains with exactly 9 words.", "9 words", "nine_words"),
    # ranking: the position is counted from the end the question names ("rank:<what the question asks for>")
    ("R1", "Max is faster than Leo. Leo is faster than Nia. Oz is slower than Nia. Who is the second slowest?",
     "Nia", "rank:second slowest"),
    ("R2", "Kim is younger than Lou. Mo is older than Lou. Ned is younger than Kim. Who is the third youngest?",
     "Lou", "rank:third youngest"),
    ("R3", "Ada is taller than Bo. Cy is taller than Ada. Di is shorter than Bo. Who is the second tallest?",
     "Ada", "rank:second tallest"),
]
