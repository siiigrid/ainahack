# 🧭 data/cultura — Diari de viatge cultural de Catalunya (per a infants)

Material cultural de Catalunya classificat **per vegueria** i **per tema**
(`gegants`, `castellers`, `folklore`), pensat per fer un diari de viatge per a nens.
Tot el contingut és **en català**.

## Estructura

```
data/cultura/
├── README.md               aquest fitxer
├── index.json              índex global: vegueries, comarques, temes, recomptes
├── arxiu_index.json        índex tècnic de l'extracció d'arxius
├── histories.json          índex de les 24 històries (text, model, verificació)
├── joc/
│   ├── index.html          🎮 el joc (tria vegueria + tema → curiositat a l'atzar
│   │                          + botó per llegir la història d'aquella terra)
│   └── dades_joc.json      les cartes i les històries del joc
└── <vegueria>/             alt-pirineu-i-aran, barcelona, camp-de-tarragona,
    │                       catalunya-central, comarques-gironines, penedes,
    │                       ponent, terres-de-l-ebre
    ├── DIARI.md            pàgina del diari de viatge, en llenguatge per a nens
    ├── vegueria.json       resum: comarques, temes, municipis, recomptes
    ├── arxiu_resum.json    estadístiques de l'extracció d'arxius
    ├── histories/
    │   ├── gegants.md      📖 història per a nens + els fets reals d'on surt
    │   ├── castellers.md
    │   ├── folklore.md
    │   └── histories.json  el mateix en dades, amb `fets_usats` i `verificacio`
    ├── gegants/
    │   ├── fitxa.md        explicació per a nens + on veure-ho + repte
    │   ├── curiositats.json  frases curtes aptes per a infants (alimenten el joc)
    │   ├── destacats.json    les millors fitxes d'arxiu (amb imatge)
    │   ├── arxiu_items.jsonl  TOTES les fitxes d'arxiu del tema
    │   └── wikipedia.json     articles de la Viquipèdia (text + imatges)
    ├── castellers/         (mateixos fitxers)
    └── folklore/           (mateixos fitxers; amb subtemes:
                             foc-i-diables, bestiari, danses-i-musica,
                             festes-i-tradicions)
```

## Camps d'una fitxa d'arxiu (`arxiu_items.jsonl`, `destacats.json`)

| camp | descripció |
|---|---|
| `titol`, `descripcio` | text del catàleg de l'arxiu |
| `any`, `data_inici`, `data_fi` | datació |
| `tema`, `subtemes`, `altres_temes` | classificació temàtica |
| `vegueria`, `comarca`, `municipis` | localització |
| `categories`, `persones` | descriptors del catàleg |
| `imatge_url` | enllaç directe a la fotografia |
| `arxiu`, `fons` | procedència |

## Camps d'una curiositat (`curiositats.json`)

`tipus` (`fotografia` o `explicacio`), `text`, `titol`, `lloc`, `any`,
`imatge`, `url`, `font`, `tema`, `vegueria`.

Les curiositats passen un filtre d'adequació per a infants: es descarten els
textos sobre guerra, bombardejos, funerals o morts, i els que tenen entitats
emmascarades (`<unk>`, `LOC`, `PER`).

## Les històries (`histories/`)

Vint-i-quatre contes (un per vegueria i tema) escrits pel model **alia-40b** del
hackathon, amb el raonament desactivat (`chat_template_kwargs.enable_thinking =
false`; si es deixa actiu es menja el pressupost de tokens i torna respostes
buides).

El model **no escriu de memòria**: el prompt només conté fets d'aquest dataset
(peus de foto d'arxiu amb poble i any, i frases d'articles de la Viquipèdia), i
cada fitxa guarda a `fets_usats` els fets exactes que se li van donar.

Després hi ha una **verificació automàtica** (`scrapping/fix_histories.py`): tots
els anys, les xifres de castell (`pilar de set`…) i els noms propis que surten al
conte han de constar a les fonts; si no, es torna a demanar la història fins a
quatre vegades i el que queda es marca a `verificacio`. Ara mateix **24 de 24
estan verificades** sense cap dada externa.

## Fonts

- **Arxius en Línia** — Departament de Cultura, Generalitat de Catalunya
  (fotografies històriques i descripcions de catàleg).
- **Viquipèdia en català** — textos explicatius i imatges (CC BY-SA).

## Com es torna a generar

```bash
python3 scrapping/build_cultura.py        # mina el dataset d'arxius per temes
python3 scrapping/build_cultura_wiki.py   # afegeix textos i imatges de la Viquipèdia
python3 scrapping/build_cultura_fitxes.py # genera fitxes, curiositats i el diari
python3 scrapping/build_histories.py      # escriu les històries amb alia-40b
python3 scrapping/fix_histories.py --tot  # refà i verifica les històries
python3 scrapping/build_joc.py            # genera data/cultura/joc/index.html
```
