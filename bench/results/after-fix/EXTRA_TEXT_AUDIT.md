# Audyt `extra_text` przed/po (replay)

- przed: **41**, po: **26**, zniknęło z treści: **10**, przepływ (scalenie/reflow): **11**, przetrwałe: **20**, nowe: **6**

## Zniknęło z treści (żywa pagina, numer strony, nagłówek działu)

- `columns-083a6ecb`: 69430
- `columns-083a6ecb`: Federal Register / Vol. 81, No. 194 / Thursday, October 6, 2016 / Rules and Regulations
- `furniture-0234340f`: The Rim of the Wheel
- `furniture-0234340f`: Riding and Mounted Combat
- `furniture-0234340f`: 535
- `furniture-0234340f`: Edward Ze (Order 44483214)
- `lists-06bec611`: 12
- `tables-0147a2fc`: THE TIMES Wednesday January 8 2025
- `tables-038ecb4c`: LibreTexts™
- `tables-038ecb4c`: 1.5.7

## Reflow: linia zniknęła jako osobna, ale treść jest w scalonej linii

- `tables-0147a2fc`: Business
- `tables-0147a2fc`: £26m
- `tables-0147a2fc`: Total impact of national insurance changes (▲ 2.9%)
- `tables-0147a2fc`: £21m
- `tables-0147a2fc`: Total effect of national living wage (▲ 2.3%)
- `tables-0147a2fc`: £18m
- `tables-0147a2fc`: Effect of normal inflation at 2 per cent on total wages (▲ 2%)
- `tables-0147a2fc`: £65m
- `tables-0147a2fc`: Total wage cost increase (▲ 7.2%)
- `tables-0147a2fc`: Next can cope. Wolfson will offset higher staff costs with productivity savings and a 1 per cent rise in prices. But, wi
- `tables-0147a2fc`: cent versus 2024-25's 5.5 per cent and 10 per cent. True, he's renowned for downplaying his forecasts, even if he says: 

## Przetrwałe — dlaczego

| dokument | linia | etykieta | bbox | y | powód |
| --- | --- | --- | --- | ---: | --- |
| `furniture-0234340f` | A beast and rider count with melee weapons. | Text | [169, 921, 926, 986] | 0.561 | blok nie leży przy krawędzi (y=0.56 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `furniture-0234340f` | [Obraz] | — | — | — | placeholder obrazu — marker, nie treść (diff liczy go jako nadmiar) |
| `lists-06bec611` | Generate , where , ( ). | — | — | — | linia powstała ze scalenia bloków — nie odpowiada jednemu bboxowi |
| `tables-0147a2fc` | Wolfson tidings spell trouble ahead | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |
| `tables-0147a2fc` | BUSINESS COMMENTARY Alistair Osborne | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |
| `tables-0147a2fc` | Christmas traditions aren't always fair. Take the one that a | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |
| `tables-0147a2fc` | Typically, Santa delivered for Next: full-price sales up an  | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |
| `tables-0147a2fc` | So, all's well with the world? Not exactly. Wolfson's season | Text | [1084, 797, 1397, 1144] | 0.424 | blok nie leży przy krawędzi (y=0.42 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `tables-0147a2fc` | The chancellor's budget raised staff costs in two ways. Firs | Text | [1084, 1140, 1397, 1362] | 0.546 | blok nie leży przy krawędzi (y=0.55 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `tables-0147a2fc` | Most employees in Next's 458 UK shops are part-timers, worki | Text | [1084, 1360, 1397, 1543] | 0.634 | blok nie leży przy krawędzi (y=0.63 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `tables-0147a2fc` | As Wolfson shows, the impact of the higher living wage and t | Text | [1084, 1538, 1397, 1758] | 0.72 | blok nie leży przy krawędzi (y=0.72 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `tables-0147a2fc` | In short, Reeve's budget has the biggest impact on poorer wo | Text | [1084, 1753, 1397, 2065] | 0.834 | przy krawędzi, ale dokument ma 1 stronę: brak drugiego wystąpienia (klucz z cyframi→# nadal wymaga ≥2 stron), etykieta nie jest PageHeader/Footer |
| `tables-0147a2fc` | A starter for six | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |
| `tables-0147a2fc` | Being a self-styled “investor”, “blackjack card counter” and | Text | [1411, 673, 1737, 902] | 0.344 | blok nie leży przy krawędzi (y=0.34 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `tables-0147a2fc` | The biggest clue? That he's nominated one of his sidekicks t | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |
| `tables-0147a2fc` | They would. Lob in Kazarian's existing director or trusteesh | Text | [1411, 1259, 1737, 1644] | 0.634 | blok nie leży przy krawędzi (y=0.63 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `tables-0147a2fc` | Reeves in a pickle | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |
| `tables-0147a2fc` | No one's yet hit an iceberg — or any other sort of lettuce.  | Text | [1411, 1714, 1737, 1902] | 0.79 | blok nie leży przy krawędzi (y=0.79 wysokości, próg 0,12/0,88) — reguła żywej paginy go nie obejmuje |
| `tables-0147a2fc` | It leaves Rachel Reeves in a bit of a pickle. With borrowing | Text | [1411, 1898, 1737, 2165] | 0.887 | przy krawędzi, ale dokument ma 1 stronę: brak drugiego wystąpienia (klucz z cyframi→# nadal wymaga ≥2 stron), etykieta nie jest PageHeader/Footer |
| `tables-0147a2fc` | alistair.osborne@thetimes.co.uk | — | — | — | treść obecna w GT, ale diff widzi ją jako nadmiar, bo GT ma inną kolejność czytania na tej stronie (kategoria column_order, nie żywa pagina) |

## Nowe (po fix flow)

- `tables-0147a2fc`: £26m Total impact of national insurance changes (▲ 2.9%)
- `tables-0147a2fc`: £21m Total effect of national living wage (▲ 2.3%)
- `tables-0147a2fc`: £18m Effect of normal inflation at 2 per cent on total wages (▲ 2%)
- `tables-0147a2fc`: £65m Total wage cost increase (▲ 7.2%)
- `tables-0147a2fc`: Higher costs of employing low-paid, part-time workers could deter retailers from hiring, reducing opportunities for thos
- `tables-0147a2fc`: Next can cope. Wolfson will offset higher staff costs with productivity savings and a 1 per cent rise in prices. But, wi
