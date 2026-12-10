# Service de parole — lecture karaoké

Microservice qui **lit un texte à voix haute et donne l'instant de chaque mot**. Le tuteur s'en
sert pour la lecture karaoké : pendant l'écoute, le mot prononcé est surligné. C'est utile
notamment aux élèves dyslexiques (préférences « audio » et « karaoké » du profil).

Le surlignage n'aide que s'il tombe sur le bon mot. L'ancienne méthode répartissait la durée de
l'audio également entre les mots : elle se décalait vite. Les mots longs, les pauses après un
point ou les nombres lus en toutes lettres la faisaient dériver. Ce service mesure donc les temps
au lieu de les deviner.

## De bout en bout

```
réponse du tuteur (texte des blocs, 4000 caractères max)
   │  profil : audio_enabled, karaoke_mode, audio_speed (0,5 à 2)
   ▼
generate_audio ──POST /v1/audio/karaoke──► service de parole (GPU)
                                            1. Kokoro lit le texte      → audio 24 kHz
                                            2. Whisper réécoute l'audio → mots entendus + temps
                                            3. recalage sur le texte    → un temps par mot écrit
                 ◄── MP3 + [{mot, début, fin}] ─┘
   ▼
bloc audio en tête de réponse ─► lecteur : surlignage du mot courant,
                                  clic sur un mot = reprise à ce mot
```

## Les trois étapes

1. **Synthèse (Kokoro-82M, Apache-2.0).** Le texte est converti en phonèmes (misaki, espeak-ng
   pour le français). Un encodeur conditionné par un vecteur de style de voix les traite, un
   prédicteur fixe la durée de chaque phonème, puis un décodeur iSTFTNet produit l'onde à
   24 kHz. La vitesse demandée par le profil, de 0,5 à 2, est appliquée à ce moment-là. Langues
   disponibles : français (`ff_siwis`), anglais, espagnol, italien, portugais.
2. **Écoute (Whisper small).** Whisper transcrit l'audio produit, avec des horodatages par mot
   obtenus par l'alignement de son attention croisée. Les temps viennent donc de la voix réelle,
   pauses comprises.
3. **Recalage (`align.py`, sans modèle).** Les mots entendus sont rapprochés des mots écrits.
   Après normalisation (casse, accents, ponctuation), on cherche la plus longue sous-suite
   commune avec `difflib`. Un mot mal entendu garde sa place. Un mot sans correspondance (« 15 »
   lu « quinze ») se partage l'intervalle entre ses voisins, au prorata de sa longueur.
   L'élève voit donc toujours **son texte**, mot pour mot, et non la transcription.

Si Whisper échoue, le son est quand même rendu. Les temps sont alors répartis selon la longueur
des mots, ce qui reste meilleur qu'une répartition égale.

## Lancer

Mêmes prérequis que le service de diffusion : Docker Desktop (WSL 2) avec le GPU NVIDIA. Les
deux services partagent la même image de base PyTorch.

```bash
# dans .env : TUTOR_SPEECH_SERVICE_URL=http://speech:8003
docker compose --profile gpu up --build speech api
```

- Le premier démarrage télécharge Kokoro (environ 330 Mo) et Whisper small (environ 1 Go) dans
  le volume `speech_models`.
- `GET http://localhost:8003/ready` indique les deux modèles, le device et les langues
  disponibles.
- Côté tuteur, l'audio est produit pour les profils dont les préférences le demandent. Le service
  de parole est prioritaire sur un TTS compatible OpenAI (`TUTOR_TTS_MODEL`) si les deux sont
  configurés.

Pour tester sans GPU ni modèle : `SPEECH_ENGINE=fake` produit une tonalité de longueur
proportionnelle au texte.

## API

`POST /v1/audio/karaoke`

| champ | défaut | rôle |
|---|---|---|
| `text` | — | texte à lire (6000 caractères max) |
| `language` | `fr` | `fr`, `en`, `es`, `it`, `pt` ; une autre langue donne une erreur 422 |
| `speed` | 1.0 | de 0,5 à 2 |
| `voice` | voix de la langue | une voix Kokoro, par exemple `ff_siwis` |
| `timings` | `true` | `false` : audio seul, sans passage par Whisper |

Réponse : `audio_base64`, `mime_type` (`audio/mpeg`, ou `audio/wav` si l'encodage MP3 est
indisponible), `duration_ms`, `words` (`word`, `start_ms`, `end_ms`), `voice`, `tts_model`,
`aligner`, `elapsed_ms`. Une clé partagée optionnelle (`SPEECH_SERVICE_API_KEY`) est attendue
dans `Authorization: Bearer …`.

## Limites connues

- **Arabe.** Kokoro ne parle pas arabe. Pour l'instant, une réponse en arabe n'a pas d'audio :
  l'élève voit l'avertissement « La génération audio a échoué ». Il faudrait un autre modèle de
  voix pour cette langue.
- **Pas un modèle de diffusion.** Kokoro est un modèle de type StyleTTS 2 sans étape de
  diffusion. Un TTS par *flow matching*, de la même famille que la diffusion (F5-TTS par
  exemple), pourrait le remplacer derrière la même API. Mais ses poids pré-entraînés sont sous
  licence non commerciale, et le français demande un checkpoint communautaire.
- **Une requête à la fois par GPU.** Les deux modèles tiennent avec SD-Turbo dans les 6 Go d'une
  RTX 3050, en fp16.

## Tests

```bash
cd tuteur_educatif
python -m pytest backend/speech/tests --rootdir=backend/speech -o testpaths=
```

Ils couvrent le recalage (accents, nombres, mots mal entendus, temps croissants) et le contrat
HTTP avec les moteurs factices. Ni GPU ni modèle nécessaires.
