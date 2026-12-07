# Weak-lighting rules compared with the manual check

Sample: `dark_streets_sample_verificado.xlsx` (20 streets flagged weakly lit by rule A, checked in Google Street View on 2026-11-26). Evaluable: 14 (lit 9, weak 5: "poucos" and "não" count as weak). *Unavailable*: inside an area without municipal lighting (mask); *removed*: no longer in the walking network (pedestrian exclusions). Neither counts as an error.

**Caution.** The sample contains only streets rule A flagged, so it measures false alarms well and missed dark streets not at all; 14 cases decide nothing on their own. The second sample (with lit controls) checks both.

| Rule | Correct | Lit called weak | Weak called lit | Unavailable or removed | Errors | Errors without mask and network fix |
|---|---:|---:|---:|---:|---:|---:|
| A. mean distance > 20 m (current) | 4 | 7 | 0 | 3 | **7** | 9 |
| B. > 40 m on trunk/primary/secondary, > 20 m elsewhere | 5 | 5 | 1 | 3 | **6** | 8 |
| C. as B, tertiary also 40 m | 6 | 4 | 1 | 3 | **5** | 7 |
| D. as B with 45 m / 25 m | 5 | 5 | 1 | 3 | **6** | 8 |
| E. spacing: < 2 lamps per 100 m within 30 m | 4 | 5 | 2 | 3 | **7** | 9 |
| F. spacing: < 2 lamps per 100 m within 40 m | 6 | 3 | 2 | 3 | **5** | 7 |
| G. spacing: < 1.5 lamps per 100 m within 40 m | 5 | 3 | 3 | 3 | **6** | 8 |

Per street (evaluable and not evaluable):

| Street | Parish | Checked | Class | Mean distance (m) | Lamps/100 m ≤ 30 m | ≤ 40 m | Mask | In network | A | B | C | D | E | F | G |
|---|---|---|---|---:|---:|---:|---|---|---|---|---|---|---|---|---|
| Pista da Encosta dos Montes Claros | Ajuda | não | unclassified | 98.6 | 0.0 | 0.0 |  | yes | weak | weak | weak | weak | weak | weak | weak |
| Avenida de Brasília | Alcântara | sim | primary | 44.0 | 0.0 | 0.0 |  | yes | weak | weak | weak | lit | weak | weak | weak |
| Tapada da Ajuda | Alcântara | sem imagem | unclassified | 127.1 | 0.0 | 0.0 | yes | yes | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable |
| Tapada da Ajuda | Alcântara | sem imagem | unclassified | 151.4 | 0.0 | 0.0 | yes | yes | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable |
| Rua de Moçambique | Arroios | sim | residential | 40.6 | 2.25 | 3.38 |  | yes | weak | weak | weak | weak | lit | lit | lit |
| Avenida Sidónio Pais | Avenidas Novas | poucos | residential | 25.4 | 4.96 | 12.41 |  | yes | weak | weak | weak | weak | lit | lit | lit |
| Avenida da Índia | Belém | sim | primary | 22.1 | 1.25 | 5.01 |  | yes | weak | lit | lit | lit | weak | lit | lit |
| Avenida de Brasília | Estrela | sim | tertiary | 34.1 | 0.0 | 5.17 |  | yes | weak | weak | lit | weak | weak | lit | lit |
| Avenida de Brasília | Estrela | sim | tertiary | 44.5 | 0.0 | 0.0 |  | yes | weak | weak | weak | weak | weak | weak | weak |
| Rua 13 | Estrela | sem imagem | footway | 150.7 | 0.0 | 0.0 | yes | yes | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable |
| Rua 4A | Estrela | sem imagem | footway | 84.5 | 0.0 | 0.0 | yes | yes | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable |
| Rua 7A | Estrela | sim | footway | 115.3 | 0.0 | 0.0 | yes | yes | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable |
| Rua F | Estrela | sem imagem | footway | 71.4 | 0.0 | 0.0 | yes | yes | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable |
| Rua da Cintura do Porto de Lisboa | Estrela | sim | service | 237.4 | 0.0 | 0.0 | yes | yes | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable | unavailable |
| Avenida Infante Dom Henrique | Marvila | poucos | trunk | 32.9 | 2.4 | 4.81 |  | yes | weak | lit | lit | lit | lit | lit | lit |
| Aeroporto da Portela | Olivais | poucos |  | 127394.2 | 0.0 | 0.0 |  | no | removed | removed | removed | removed | removed | removed | removed |
| Alameda das Comunidades Portuguesas | Olivais | sim | primary | 121.6 | 0.0 | 0.0 |  | yes | weak | weak | weak | weak | weak | weak | weak |
| Avenida de Berlim | Olivais | sim | primary | 37.9 | 5.7 | 7.6 |  | yes | weak | lit | lit | lit | lit | lit | lit |
| Rua 2 | Olivais | poucos | footway | 43.9 | 0.0 | 1.52 |  | yes | weak | weak | weak | weak | weak | weak | lit |
| Rua C | Olivais | sim | residential | 121.8 | 0.0 | 0.0 |  | yes | weak | weak | weak | weak | weak | weak | weak |
