# Process Log

Dhyan Suresh Agni

I used Claude Code for most of the implementation. It wrote most of the code, tests, Docker setup, evaluation harness, slide-deck generator, and demo scripts, and helped debug the project. GPT-5.4-mini powered the agent and benchmark; I used it as the model being evaluated, not as a coding tool.

I chose to build a job-application agent that requires approval before submitting, using a mock employer site and a fake persona. I also set rules against fabricated results and borrowed code, and wanted safety checks enforced in code rather than prompts. I approved the $4.90 benchmark spend and switched to GPT-5.4-mini when I had credits.

I didn't copy code from any outside source. The libraries I used are listed in ATTRIBUTIONS.md. I looked at a friend's public job-autopilot repo only to see how Greenhouse forms behave, and I didn't use any of its code.

The most important failure was found during the 1,620-session benchmark: the agent reused "without sponsorship" for a question about requiring sponsorship. I asked Claude Code to add a guard so a yes/no answer is never reused when the question means the opposite. After that, I re-ran the hard tier with the live model and got 0 silent errors.

I also ran dry runs myself on a few real Greenhouse postings, like Reddit, SingleStore and ID.me, and checked the values the agent filled against my profile before approving. The project was checked with 581 automated tests, browser tests, benchmarks, attack runs, a Docker restart test, and comparisons against the ATS's own records. I learned that prompts alone don't make reliable guardrails, and that AI-generated work needs clear constraints and careful verification.
