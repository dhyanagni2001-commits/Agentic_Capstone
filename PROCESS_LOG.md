# Process Log: Dhyan Suresh Agni

I used Claude Code for most of the implementation. It wrote most of the code, tests, Docker setup, evaluation harness, slide-deck generator, and demo scripts, and helped debug the project. GPT-5.4-mini powered the agent and benchmark; I used it as the model being evaluated, not as a coding tool.

I chose to build a job-application agent that requires approval before submitting, using a mock employer site and a fake persona. I also set rules against fabricated results and borrowed code, and wanted safety checks enforced in code rather than prompts. I approved the $4.90 benchmark spend and switched to GPT-5.4-mini when I had credits.

No external code was copied; libraries are used through their APIs and listed in ATTRIBUTIONS.md. I read a friend's public job-autopilot repository only to cross-check Greenhouse behaviour; no code from it was used.

The most important failure was found during the 1,620-session benchmark: the agent reused "without sponsorship" for a question about requiring sponsorship. I had Claude Code add a guard against reusing yes/no answers when the question's meaning flips, and a live re-run of the hard tier then had 0 silent errors.

The project was checked with 581 automated tests, browser tests, benchmarks, attack runs, a Docker restart test, and comparisons against the ATS's own records. I learned that prompts alone don't make reliable guardrails, and that AI-generated work needs clear constraints and careful verification.
