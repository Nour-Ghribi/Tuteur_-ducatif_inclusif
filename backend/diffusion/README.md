# Service de diffusion — contenus éducatifs multimodaux

Microservice qui génère des **illustrations par un modèle de diffusion latente** (texte → image).
Le tuteur l'appelle pour deux formats : **« Image résumée »** et **« Vidéo explicative »**.

Il est séparé de l'API parce qu'il a besoin d'un GPU et de PyTorch : l'API reste légère et
fonctionne sans lui.

## Le format « Image résumée », de bout en bout

```
élève : « image résumée du chapitre 1 »  (ou bouton « Image résumée »)
   │
   ▼  tuteur (LangGraph)
recherche dans le cours ─► LLM (Gemini) : titre, 3 à 5 idées clés, image_prompt (anglais), alt_text
   │                                       (uniquement à partir des passages du cours)
   ▼
generate_visual ──POST /v1/images/generations──► service de diffusion (SD-Turbo, GPU)
   │                     ◄── PNG 512×512 ───────────┘
   ▼
composition (Pillow) : illustration + titre + idées clés numérotées, mention « IA »
   ▼
réponse : bloc image (texte alternatif + description longue) puis les idées clés en texte
```

Deux choix de conception :

- **La diffusion dessine, la plateforme écrit.** Les modèles de diffusion écrivent mal le texte
  (lettres déformées). Le prompt interdit donc tout texte dans l'illustration ; le titre et les
  idées clés sont écrits par programme, lisibles et fidèles au cours.
- **Accessibilité.** Les idées clés figurent aussi en texte sur la page : lecteurs d'écran,
  traduction et arabe (que Pillow ne sait pas mettre en forme) en profitent. L'image a un texte
  alternatif et une description longue.

## Le format « Vidéo explicative »

```
élève : « fais-moi une vidéo sur le chapitre 1 »  (ou bouton « Vidéo explicative »)
   ▼
LLM (Gemini), à partir des passages du cours : titre + 3 à 5 scènes
   (heading, narration, image_prompt en anglais, alt_text)
   ▼
generate_lesson, pour toutes les scènes en parallèle :
   ├─ service de diffusion (SD-Turbo) ─► illustration de la scène
   └─ service de parole (Kokoro + Whisper, backend/speech) ─► narration + temps de chaque mot
   ▼
bloc video_lesson : le navigateur enchaîne les scènes (illustration, titre, sous-titres karaoké)
puis la transcription complète, en texte, sous le lecteur
```

La vidéo n'est pas un fichier MP4 : le navigateur joue les scènes l'une après l'autre. Les
sous-titres sont donc du vrai texte, que l'élève peut agrandir, que le lecteur d'écran lit et qui
suit la voix mot à mot. On peut mettre en pause, revenir à une scène ou cliquer un mot pour le
réentendre. Il n'y a ni encodage vidéo ni ffmpeg. Si un service manque, la scène garde son texte
et la transcription reste sous le lecteur.

Sur l'exemple du manuel de SVT (chapitre « fonction reproductrice »), avec une RTX 3050 : 3 scènes
d'environ 15 s, prêtes en environ 30 s, dont la plus grande partie pour l'écriture du script par
le LLM.

### Un style selon l'âge de l'élève

Le style graphique ne vient pas du LLM : la plateforme l'ajoute selon le profil de l'élève. Elle
utilise sa tranche d'âge, ou à défaut son niveau scolaire. Ça vaut pour l'image résumée comme pour
les scènes de vidéo.

| public | profil | style |
|---|---|---|
| enfant | tranche « enfant » (6-11 ans), primaire | dessin mignon (*kawaii*), petit visage souriant, couleurs pastel, aspect crayon de couleur |
| ado | collège, lycée (et profil inconnu) | illustration éducative plate, formes simples, couleurs douces |
| adulte | université, formation d'adultes | planche d'illustration médicale et scientifique, encre et aquarelle, ombrages fins |

Le sujet est le même, et la seed aussi : seule la manière de dessiner change. Chaque style
demande un sujet unique et centré.

### Ce qu'on demande au modèle de dessiner

SD-Turbo tourne **sans guidage** : le `negative_prompt` n'a donc aucun effet. Pire, une négation
dans le prompt (« no text ») fait apparaître ce qu'elle nomme. Le client du tuteur
(`safe_prompt`) contrôle donc le prompt lui-même, pour toutes les illustrations :

- il retire les mots qui font dessiner du texte (*diagram*, *schematic*, *infographic*,
  *labeled*, *chart*…) ;
- dès qu'une personne est mentionnée, il ajoute « adultes, habillés (manches et pantalons
  longs) ». Les cours de puberté ou de reproduction sont illustrés par des organes, des cellules
  ou des symboles, jamais par des corps dénudés. Les prompts du LLM le demandent aussi ;
- le style est formulé positivement (*minimalist*, *plain white background*).

## Comment le modèle produit une image

Le modèle par défaut est `stabilityai/sd-turbo` : Stable Diffusion 2.1 **distillé par ADD**
(*Adversarial Diffusion Distillation*). Il donne une image 512×512 en **1 à 4 étapes** au lieu de
25 à 50, et tient dans les 6 Go d'une RTX 3050 en demi-précision (fp16).

1. **Encodage du texte.** Le prompt est encodé par un encodeur de texte CLIP en vecteurs de
   conditionnement.
2. **Bruit initial.** Un latent de bruit gaussien de 64×64×4 est tiré à partir de la `seed`
   (pour une image 512×512, le VAE réduit chaque côté d'un facteur 8). Même seed et même prompt
   donnent la même image : le tuteur dérive la seed du prompt, donc une même demande redonne la
   même illustration.
3. **Débruitage.** À chacune des `steps` étapes, le U-Net prédit le bruit à retirer,
   conditionné par le texte. Avec `guidance` > 1, le guidage sans classifieur
   (*classifier-free guidance*) éloigne la prédiction de celle obtenue sans texte, ou avec le
   `negative_prompt`. SD-Turbo est entraîné **sans** guidage : `guidance = 0`.
4. **Décodage.** Le décodeur du VAE transforme le latent débruité en pixels.

Tout checkpoint chargeable par `AutoPipelineForText2Image` fonctionne via `DIFFUSION_MODEL`,
par exemple `runwayml/stable-diffusion-v1-5` avec `DIFFUSION_DEFAULT_STEPS=25` et
`DIFFUSION_DEFAULT_GUIDANCE=7.5`, ou SDXL-Turbo sur un GPU plus grand.

## Lancer

Prérequis : Docker Desktop (moteur WSL 2) et un pilote NVIDIA récent sous Windows. Le GPU est
alors visible dans les conteneurs. PyTorch tourne dans le conteneur Linux, donc Smart App
Control ne le bloque pas.

```bash
# vérifier que Docker voit le GPU
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi

# service de diffusion + API (le profil gpu active le service)
# dans .env : TUTOR_DIFFUSION_SERVICE_URL=http://diffusion:8002
docker compose --profile gpu up --build diffusion api
```

- Le premier démarrage télécharge le modèle (environ 2,5 Go) dans le volume `diffusion_models`.
  Il reste en cache ensuite.
- `GET http://localhost:8002/ready` indique le modèle, le device (`cuda`) et si les poids sont
  chargés.
- Le frontend (`npm run dev`) passe par l'API sur le port 8000, sans rien changer.

Sans GPU, le service tourne sur CPU : c'est lent, plusieurs minutes par image. Pour tester le
reste de la chaîne, `DIFFUSION_ENGINE=fake` renvoie un dégradé déterministe, sans modèle.

## API

`POST /v1/images/generations`

| champ | défaut | rôle |
|---|---|---|
| `prompt` | — | description de la scène (anglais) |
| `negative_prompt` | — | ce qu'il faut éviter (utilisé si `guidance` > 1) |
| `width`, `height` | 512 | multiples de 64, de 256 à 1024 |
| `steps` | `DIFFUSION_DEFAULT_STEPS` (4) | étapes de débruitage |
| `guidance` | `DIFFUSION_DEFAULT_GUIDANCE` (0) | échelle du guidage sans classifieur |
| `seed` | aléatoire | reproductibilité |

Réponse : `image_base64` (PNG), `model`, `seed`, `steps`, `width`, `height`, `elapsed_ms`.
Une clé partagée optionnelle (`DIFFUSION_SERVICE_API_KEY`) est attendue dans
`Authorization: Bearer …`.

## Limites connues

- **Exactitude scientifique.** Une illustration générée peut être anatomiquement ou
  scientifiquement fausse. Elle sert de support visuel ; le contenu de référence reste dans les
  idées clés tirées du cours. L'image porte la mention « Illustration : IA, à vérifier avec ton
  cours ».
- **Une requête à la fois par GPU.** Les requêtes sont sérialisées. Avec SD-Turbo sur une
  RTX 3050, compter environ 1 à 3 secondes par image une fois le modèle chargé.
- **Licence.** SD-Turbo est sous *Stability AI Community License* : vérifier qu'elle convient à
  l'usage prévu, ou utiliser un checkpoint sous licence ouverte (SD 1.5, CreativeML OpenRAIL-M).

## Tests

```bash
cd tuteur_educatif
python -m pytest backend/diffusion/tests --rootdir=backend/diffusion -o testpaths=
```

Ils utilisent le moteur factice : ni GPU ni modèle nécessaires.
