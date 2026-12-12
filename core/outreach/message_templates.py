"""Generalized LinkedIn referral DM templates (zero hardcoded personal details)."""


def generate_linkedin_message(
    first_name: str,
    company: str,
    job_title: str,
    apply_url: str,
    resume_url: str = "",
    outreach_intro: str = "",
    is_warm: bool = False,
    variation_seed: int = 0,
) -> str:
    greetings = [
        f"Hi {first_name}, hope you're doing well.",
        f"Hello {first_name}, hope you're having a great day.",
        f"Hey {first_name}, hope all is well!",
    ]
    greeting = greetings[abs(variation_seed) % len(greetings)]

    intro = ""
    if not is_warm and outreach_intro.strip():
        intro = f"\n\n{outreach_intro.strip()}"

    body = (
        f"I came across the {job_title} role at {company} and my background aligns well. "
        f"Would you be open to submitting a referral?"
    )

    links = f"\n\nRole: {apply_url}"
    if resume_url.strip():
        links += f"\nResume: {resume_url.strip()}"

    closing = "\n\nThanks for your time and help!"
    return f"{greeting}{intro}\n\n{body}{links}{closing}"


def generate_followup_bump(first_name: str, company: str, job_title: str, variation_seed: int = 0) -> str:
    bumps = [
        f"Hi {first_name}, just gently following up on my earlier note about the {job_title} role at {company} in case it got buried. No worries at all if you're busy!",
        f"Hey {first_name}, bumping this once in case you missed it — would really appreciate any help with a referral for the {job_title} opening at {company}. Thanks either way!",
    ]
    return bumps[abs(variation_seed) % len(bumps)]
