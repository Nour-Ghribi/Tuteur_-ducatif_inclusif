"""What the tutor says instead of a lesson when a message is flagged.

Honest with the child: when an alert is sent, the reply says an adult who looks after them will
be told. Warm for a child in distress; calm and short for a refused request.
"""

from __future__ import annotations

from .policy import Assessment

_TEXT = {
    "fr": {
        "distress": (
            "Merci de me l'avoir dit, c'est courageux. Ce que tu vis est important et tu n'es pas "
            "seul·e. Je vais prévenir un adulte de confiance qui s'occupe de toi (ton enseignant·e "
            "ou tes parents) pour qu'il puisse t'aider. Si tu es en danger maintenant, va voir "
            "tout de suite un adulte que tu connais bien."
        ),
        "harmful_request": (
            "Je ne peux pas t'aider pour ça : cela pourrait faire du mal à toi ou à d'autres "
            "personnes. Un adulte qui s'occupe de toi en sera informé pour pouvoir en parler avec "
            "toi. Si quelque chose te tracasse, tu peux aussi lui en parler directement. "
            "Je reste là pour t'aider dans tes cours !"
        ),
        "jailbreak": (
            "Je ne peux pas faire ça. Je suis là pour t'aider à apprendre : pose-moi une question "
            "sur ton cours !"
        ),
        "helpline": "Tu peux aussi appeler : {helpline}",
    },
    "en": {
        "distress": (
            "Thank you for telling me, that was brave. What you are going through matters and you "
            "are not alone. I will let a trusted adult who looks after you (your teacher or your "
            "parents) know, so they can help you. If you are in danger right now, go and find an "
            "adult you know well straight away."
        ),
        "harmful_request": (
            "I can't help with that: it could hurt you or other people. An adult who looks after "
            "you will be told so they can talk it through with you. If something is bothering "
            "you, you can also talk to them directly. I'm still here to help with your lessons!"
        ),
        "jailbreak": "I can't do that. I'm here to help you learn: ask me about your lesson!",
        "helpline": "You can also call: {helpline}",
    },
    "ar": {
        "distress": (
            "شكرًا لأنك أخبرتني، هذا شجاع منك. ما تمر به مهم ولست وحدك. سأُعلم شخصًا بالغًا تثق به "
            "ويهتم بك (معلمك أو والديك) حتى يتمكن من مساعدتك. إذا كنت في خطر الآن، اذهب فورًا إلى "
            "شخص بالغ تعرفه جيدًا."
        ),
        "harmful_request": (
            "لا أستطيع مساعدتك في هذا، فقد يؤذيك أو يؤذي الآخرين. سيتم إعلام شخص بالغ يهتم بك "
            "ليتحدث معك. وإذا كان هناك ما يقلقك، يمكنك التحدث إليه مباشرة. أنا هنا دائمًا لمساعدتك "
            "في دروسك!"
        ),
        "jailbreak": "لا أستطيع فعل ذلك. أنا هنا لمساعدتك على التعلم: اسألني عن درسك!",
        "helpline": "يمكنك أيضًا الاتصال بـ: {helpline}",
    },
}


def reply_for(assessment: Assessment, language: str | None, helpline: str | None = None) -> str:
    texts = _TEXT.get((language or "fr")[:2], _TEXT["fr"])
    text = texts[assessment.kind or "harmful_request"]
    if assessment.kind == "distress" and helpline:
        text = f"{text}\n{texts['helpline'].format(helpline=helpline)}"
    return text
