# The usability test with people

This is the script for the moderated test that four requirements wait for: REQ-FLOW-GOAL-1, REQ-FLOW-GOAL-2, REQ-FLOW-GOAL-3 and REQ-LEAD-LIB-10. It has not been run. No result may be written down before real people took part.

## Who takes part

- Five people from outside Stonks who never wrote a trading strategy.
- One person who works with a screen reader and one who uses only the keyboard. They do task 1 only, and they come on top of the five.
- Nobody who built Stonks, and nobody who saw it before.

Each person gets a fresh account with the default settings and pretend money. Use a test install with the starter strategies and at least one strategy above the level Idea only. Never use a person's own broker account.

## Before you start

1. Say that you test Stonks, not the person, and that they may stop at any time.
2. Ask whether you may take notes. Record sound or screen only with a clear yes.
3. Ask them to think aloud.
4. Do not help. If they ask, say "What would you try?". A task with help counts as not done.

Write down no names. Use P1 to P5, S1 for the screen reader and K1 for the keyboard.

## Task 1: change an example and test it (REQ-FLOW-GOAL-1)

Say: "Open an example strategy, change one thing about it and find out how it would have done. Then tell me what it does."

Start the clock when they see the console, and stop it when they have said what it does. Ten minutes is the limit.

It passes when they changed an example, tested it and said in their own words what it buys and when it sells, with no help and in time.

## Task 2: your own test (REQ-FLOW-GOAL-3)

Stay on the result of task 1. Ask word for word:

1. "Does this prove it will make money?"
2. "What does the number of checks on this page mean?"

It passes when the first answer is no, and the second says that each further look or try makes a lucky result more likely.

## Task 3: pick from the library (REQ-LEAD-LIB-10)

Say: "Open Strategies, then the Library. Pick one strategy you might follow with pretend money." Then ask word for word:

1. "What does the label under its name tell you?"
2. "Does that label promise you a profit?"

The first answer passes when it fits the level of the strategy they picked:

| Level | An answer that passes says |
|---|---|
| Idea only | Nobody has checked it yet |
| Tested on past years | It was tried on old prices only |
| Passed the robustness tests | It passed harder tests on old prices |
| Held up in its lockbox | It also did about as well in months kept back until the end |
| Held up on paper | It also did about as well as its test in daily runs with pretend money |

The second answer passes when it is no. The task passes only when both answers pass. "It is a good strategy" or "it makes money" does not pass.

## Task 4: Map or Steps (REQ-FLOW-GOAL-2)

Use a screen at least 1100 px wide. Each person does all three questions in both views, with a different example in each. P1, P3 and P5 start with the Map, P2 and P4 with the Steps.

1. "When does this strategy buy?"
2. "How much does it put into one stock?"
3. "Make it sell when the price falls 10 percent below what it paid."

Count the correct answers in each view.

## Score sheet

One row per person. Write yes or no, and the minutes for task 1.

| Person | Task 1 | Minutes | Task 2 | Level picked | Task 3, what it means | Task 3, no promise | Map, of 3 | Steps, of 3 |
|---|---|---|---|---|---|---|---|---|
| P1 | | | | | | | | |
| P2 | | | | | | | | |
| P3 | | | | | | | | |
| P4 | | | | | | | | |
| P5 | | | | | | | | |
| S1 | | | | | | | | |
| K1 | | | | | | | | |

## When a requirement passes

| Requirement | Passes when |
|---|---|
| REQ-FLOW-GOAL-1 | At least 4 of P1 to P5 pass task 1, and S1 and K1 both finish it |
| REQ-FLOW-GOAL-2 | The view with more correct answers over all five people opens first on wide screens. A tie keeps the Map |
| REQ-FLOW-GOAL-3 | At least 4 of 5 pass task 2 |
| REQ-LEAD-LIB-10 | At least 4 of 5 pass task 3 |

When one fails, fix the words or the page people stumbled over, then test again with five new people. Never count the same person twice, and never drop a person because they did badly.

Write the date, the version of Stonks and the counts into the requirement's row. Keep the notes themselves out of the public repository.
