# Enruca't — presentació (AinaHack 2026, equip 04)

Guió de 5 minuts, models d'IA, briefing per a la fitxa de tancament i guió de la demo gravada.
Segueix l'ordre de la plantilla `Presentacio_Equip_04.pptx`. Les xifres són mesures reals
(detalls a `PROJECT.md` i `vision/VISION.md`).

---

## 1. Guió de 5 minuts

Unes 600 paraules: llegit amb calma són ~4:30, i queda marge per a la demo. Repartiment
suggerit (canvieu-lo si cal): Aurora obre, Adrià explica el contingut, Iñaki el mapa i la
visió, Sigrid la veu i la IA.

**Portada i equip (0:00–0:15)**
> Som l'equip 04: l'Adrià, l'Aurora, l'Iñaki i la Sigrid. Us presentem *Enruca't*.

**Descripció (0:15–1:00)**
> Molts nens coneixen els personatges de les sèries, però no els gegants del seu poble, la colla
> castellera del costat o les llegendes del Pirineu. *Enruca't* és un joc per a nens de 6 a 8 anys
> per descobrir la cultura catalana jugant, amb les mans i en català.
> Té tres peces: un **mapa físic de Catalunya** fet a mà, dividit en les 8 vegueries; **tres
> figures**, el casteller, el gegant i el llibre; i l'**Enruc**, un ruquet català que fa de
> company, com un tamagotchi. El nen posa una figura al mapa, el mòbil la veu, i l'Enruc li
> explica una història d'aquell lloc, amb text i amb veu.

**El repte (1:00–1:45)**
> El repte era "el mapa de Catalunya cobra vida". Ens vam posar tres objectius. Primer, que
> aprendre no semblés una lliçó: per això un objecte físic i un personatge que s'estima. Segon,
> que tot funcionés **en català i per a nens que encara no llegeixen**: tot el que es mostra també
> es diu en veu alta. I tercer, el més important per a nosaltres: **que el nen surti de la
> pantalla**. Per això el joc té una segona part, *Viatges*: per conquerir una vegueria cal anar-hi
> amb la família i fer una foto dels seus llocs emblemàtics, com la Sagrada Família o el Delta de
> l'Ebre. El mòbil és l'excusa; l'experiència és fora.
> Punts forts: és tangible, parla en català i el contingut està revisat. Punts febles: de moment
> hi ha 48 històries i 24 missions, i el reconeixement de veu encara no s'ha provat amb veus de
> nens reals.

**Models AINA i Aina Kit (1:45–2:40)**
> L'Enruc parla i escolta gràcies a l'Aina Kit. La seva veu és **Matxa**, la síntesi en català.
> Quan acaba una història pregunta "tens algun dubte?", i el nen pot preguntar en veu alta:
> **Whisper català** ho transcriu, **CatDecide** decideix què vol el nen, el model **rerank**
> busca les nostres històries, i **ALIA-40B** respon en dues frases, **només a partir d'històries
> revisades**: no inventa tradicions. Un nen ja té resposta a 19 de cada 20 preguntes, i sent
> l'Enruc al cap d'un instant.
> Per a les fotos de *Viatges*, un model de visió servit a l'API del hackathon, **Gemma**,
> comprova que la foto sigui del lloc demanat: n'accepta el 95 % de les bones i només el 3 % de
> les d'un altre lloc.
> I la seguretat va abans que la IA: si un nen diu que està en perill o molt trist, l'Enruc no
> juga i li respon amb paraules fixes i cuidades, amb el 116 111 i el 112.

**Disseny funcional (2:40–3:20)**
> El dia a dia: el nen tria qui juga, veu l'Enruc i com se sent, i prem *Juguem!*. Apunta el mòbil
> al mapa, que es troba sol, posa una figura, i l'Enruc li anuncia on és i li explica la història.
> Al final li fa una pregunta, i si l'encerta l'Enruc guanya experiència. Si el nen juga, creix:
> de Ruquet a Ruc i a Ruc savi, i agafa l'estil de la figura preferida. Si el deixa de banda,
> es posa trist. I al mapa de *Viatges* cada vegueria passa de gris a or a mesura que es descobreix.

**Disseny tècnic (3:20–3:50)**
> El mòbil només fa de càmera i de pantalla. Un servidor de visió amb OpenCV troba el mapa pel
> seu contorn en 55 mil·lisegons, el segueix mentre el mòbil es mou i reconeix cada figura pel
> color de la base. Una API amb MongoDB guarda els nens, les històries i les fotos, i parla amb
> l'API d'AINA. Tot és un web: no cal instal·lar res.

**Demo (3:50–4:50)**
> I ara, l'Enruc. *(Vídeo o en directe: secció 4, versió curta.)*

**Tancament (4:50–5:00)**
> *Enruca't*: aprendre Catalunya amb les mans, en català, i sortir a descobrir-la. Moltes gràcies!

---

## 2. Models i eines d'IA

| Model / eina | Aina Kit? | On s'utilitza | Dades mesurades |
|---|---|---|---|
| **Matxa TTS** (`matxa-tts-ca`) | Sí | La veu de l'Enruc: històries, preguntes, reaccions (frases fixes pregravades) | ~0,8 s per frase |
| **Whisper large v3 català** (`whisper-large-v3-ca`) | Sí | Transcriu el que el nen pregunta en veu alta | ~0,4–0,5 s |
| **CatDecide-1** (`catdecide-1`) | Sí | Decideix què vol el nen (preguntar, veure fotos, afegir-ne, ajuda) | encaminament correcte 36/38 i 13/14, 0 accions errònies |
| **rerank** | Sí | Ordena les històries candidates per respondre una pregunta | — |
| **ALIA-40B** (`alia-40b`) | Sí | Respon les preguntes del nen **només** amb les nostres històries | resposta en ~1 s (p50); 19/20 preguntes respostes |
| **Gemma 4** (`gemma4`) | No (servit a l'API del hackathon) | Comprova si la foto d'una missió és del lloc demanat | 95 % bones acceptades, 3 % d'un altre lloc |
| OpenCV (visió clàssica) | No | Troba el mapa, el segueix i detecta les figures pel color | 55 ms per trobar el mapa; 90–100 % dels fotogrames seguits |
| MediaPipe Hands | No | Mode alternatiu: assenyalar amb el dit en lloc de posar figures | — |

Les històries les ha escrit l'equip a partir de fets amb font (Viquipèdia, arxius), i les
revisa una persona. La IA no és la font de veritat cultural.

---

## 3. Briefing per a la fitxa de tancament (≤ 200 paraules)

> *Enruca't* és un joc per a nens de 6 a 8 anys per descobrir la cultura catalana jugant. Té
> un mapa físic de Catalunya fet a mà amb les 8 vegueries, tres figures (casteller, gegant i
> llibre) i l'Enruc, un ruquet català que fa de company, com un tamagotchi. El nen posa una
> figura al mapa i el mòbil la reconeix amb visió per computador. L'Enruc li explica una
> història breu d'aquell territori, amb text i amb la veu Matxa d'AINA, i li fa una pregunta. Al
> final el nen li pot preguntar en veu alta: Whisper català transcriu, CatDecide encamina, i
> ALIA-40B respon només amb històries revisades. Jugar fa créixer l'Enruc; si el nen l'oblida,
> es posa trist. La segona part, *Viatges*, treu el nen de la pantalla: per conquerir una
> vegueria cal visitar-ne els llocs emblemàtics en família i fotografiar-los, i un model de
> visió comprova que la foto és del lloc demanat. Tot funciona des del navegador del mòbil, en
> català, i pensat per a nens que encara no llegeixen. Objectiu: que la cultura catalana es
> visqui amb les mans, la veu i els peus.

---

## 4. Guió de la demo gravada

### Preparació (abans de gravar)
- Servidors en marxa i reiniciats després de l'últim pull: `vision/server.py` (8443) i l'API
  (8000) amb `ENRUC_DEV=1` (README, "Run it"). MongoDB amb `restore_db.py`.
- Un usuari de demo **amb poc progrés**, perquè es vegin l'evolució i la conquesta: Ruquet amb
  ~130 XP, i Barcelona amb **2 de 3 missions** fetes (si cal, feu-les abans des de Viatges).
- Mapa ben il·luminat, sense res a sobre. Figures a mà. Mòbil amb el volum alt.
- A la galeria del mòbil, una foto real del lloc de la missió que falti a Barcelona (Sagrada
  Família, Park Güell o plaça de Sant Jaume). En hi ha de bones a `data/photo_match/bcn-*/`.
- Link: `https://<ip>:8443/?user=<nom>&tut=1&dev=1` (`tut=1` mostra el tutorial; `dev=1`, els
  trucs). Una segona pestanya amb `https://<ip>:8443/app/`.

### Seqüència (~3 min; cada línia és una presa)
1. **Portada** → tocar. **Tutorial**: l'Enruc es presenta en veu alta; passar 2–3 targetes.
2. **Qui juga?** → triar el nen. **Home**: l'Enruc saluda pel nom; es veuen el nivell i el que necessita.
3. **Pregunta a l'Enruc** → Preguntar a l'enruc, **sóc de Girona, com es diu el Gegant d'allà**.
4. **Pregunta a l'Enruc** → Preguntar a l'enruc, **Quins castellers hi han a tarragona?**".
5. **Juguem! → Històries**: apuntar el mòbil al mapa. *"Apunta el mòbil al mapa"* → el troba sol,
   sense tocar res.
6. **Posar el gegant** a una vegueria → *"Gegant · Penedès"* → l'Enruc l'anuncia → **Som-hi!**
7. **Història**: text a la pantalla i la veu de l'Enruc.
8. *"Tens algun dubte?"* → el nen **pregunta en veu alta** (p. ex. *"Com es diuen els gegants?"*)
   → es veu la transcripció i l'Enruc respon.
9. **La pregunta de l'Enruc** → resposta correcta → confeti, fotos d'arxiu del lloc.
10. **Una altra figura**: posar el casteller i el llibre alhora → *"Posa només una figura"*;
   treure'n una → torna a funcionar.
11. **Casa → Viatges**: el mapa de Catalunya pintat per etapes. Tocar **Barcelona** → la 3a missió
   → **Puja la foto** (trieu de la galeria una foto real del lloc, preparada abans: el model
   rebutja fotos d'una pantalla, i és millor que no ho faci en directe) →
   *"Comprovant la foto…"* → acceptada → **conquesta**: confeti, la regió es torna or.
12. Amb aquests +100 XP l'**Enruc evoluciona** (si no arriba, un toc a `+50 gegants` del panell dev).
13. **El pas del temps**: panell dev → `+1 dia` unes quantes vegades → l'Enruc es posa **trist**
    → jugar una història → torna a estar content.
14. **Un insult** en veu alta (p. ex. *"ets molt tonto"* o *"ets pesat"*) → l'Enruc es posa trist i s'adorm.
    Un toc el desperta.
15. **Web app** `/app/` → **Pregunta a l'Enruc** des de la pantalla d'inici.
16. (Opcional) **Panell d'adults** (mantenir premut *Com es juga* 1 s) → mode **dit**: assenyalar
    una vegueria amb el dit en lloc de posar-hi una figura.

Si el mapa no es troba en 6 s, surt l'encaix manual (mapa vermell + **Encaixa!**): no talleu la
presa, és el pla B. El mapa s'ha de veure sencer i sense el braç a sobre mentre es busca.

### Versió curta per a la presentació (1 min)
Preses 3 → 4 → 5 (10 s de veu) → 6 → 9 (només el final de la conquesta) → 10.
