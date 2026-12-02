# omnidocbench/tables-0a7ddeaf

- strona: `newspaper_2a6b4fa088699701a6fa9ccecfb5c25d_18.jpg`
- silnik: **direct**, czas: 11.99 s
- CER: **0.0474**, WER: **0.1374**, kolejność: **1.0**
- linie GT/OCR: 28/32
- nagłówki GT/OCR: 7/6
- testy: 0/0 zaliczone
- błędy: 30 (waga 41)

## Błędy

- **missing_line** (waga 3): linia GT nie występuje w OCR (najbliższa podobna 0.66)
  - GT: `50 CFR Part 679 [Docket No. 150916863-6211-02] RIN 0648-XE935`
- **missing_line** (waga 3): linia GT nie występuje w OCR (najbliższa podobna 0.66)
  - GT: `FORFURTHERINFORMATIONCONTACT: Steve Whitney.907-5867228.`
- **duplicate_block** (waga 2): linia powtórzona 2× (GT: 1×)
  - OCR: `[Amounts are in metric tons]`
- **heading_missing** (waga 2): nagłówek GT nie jest nagłówkiem w OCR (brak w ogóle)
  - GT: `Stepbcn Gucrtin,`
- **heading_missing** (waga 2): nagłówek GT nie jest nagłówkiem w OCR (brak w ogóle)
  - GT: `50 CFR Part 679 [Docket No. 150916863-6211-02] RIN 0648-XE935`
- **heading_false** (waga 2): nagłówek w OCR (H2) bez odpowiednika w GT
  - OCR: `## 50 CFR Part 679`
- **table_content_missing** (waga 2): tabela: 6/60 komórek obecnych
  - GT: `Sector | Pacific ocean perch | Flathead sole | Rock sole | Yellowfin sole
Eastem Aleuian district | Central Alattian district | Western Aleutian district | BSAI | BSAI | BSAI
TAC...... | 7,900 | 7,000 | 9,000 | 16,390 | 55180 | 150,530
CDQ...... | 845 | 749 | 963 | 1,537 | 5,215 | 17,013
ICA...... |`
- **table_content_missing** (waga 2): tabela: 1/49 komórek obecnych
  - GT: `Sector | 2016 Flathead sole | 2016 Rock sole | 2016 Yellowfin sole | 2017 Flathead sole | 2017 Rock sole | 2017 Yellowin sale
ABC...... | 66,250 | 161,100 | 211,700 | 64,580 | 145,000 | 203,500
TAC...... | 16,390 | 55,180 | 150,530 | 21,000 | 57,100 | 144,000
ABC surplus...... | 49,860 | 105,920 | 6`
- **duplicate_block** (waga 2): linia powtórzona 2×
  - OCR: `[Amounts are in metric tons]`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.36)
  - OCR: `69442 Federal Register / Vol. 81, No. 194 / Thursday, October 6, 2016 / Rules and Regulations`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `The authority for this action is section 4 of the Endangered Species Act of 1973, as amended (16 U.S.C. 1531 et seg.).`
  - OCR: `The authority for this action is section 4 of the Endangered Species Act of 1973, as amended (16 U.S.C. 1531 et seq. ).`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.81)
  - GT: `Stepbcn Gucrtin,`
  - OCR: `Stephen Guertin,`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.95)
  - GT: `BILLING CODE 4333-15一P`
  - OCR: `BILLING CODE 4333–15–P`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.93)
  - GT: `[FR Doc. 2016一24142 Filed 10一5一16; 8:45 am]`
  - OCR: `[FR Doc. 2016–24142 Filed 10–5–16; 8:45 am]`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.39)
  - OCR: `50 CFR Part 679`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.66)
  - OCR: `[Docket No. 150916863–6211–02]`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.37)
  - OCR: `RIN 0648–XE935`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.96)
  - GT: `AGENCY: National Marine Fisheries Service [NMFS]. National Oceanic and`
  - OCR: `AGENCY: National Marine Fisheries Service (NMFS), National Oceanic and`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `SUMMARY: NMFS is exchanging unused flathead sole Community Development Quota (CDQ) for yellowfin sole CDQ acceptable biological catch [ABC] reserves in the Bering Sea and Aleutian Islands management area. This action is necessary to allow the 2016 total allowable catch of yellowfin sole in the Bering Sea and Aleutian Islands management area to be harvested.`
  - OCR: `SUMMARY: NMFS is exchanging unused flathead sole Community Development Quota (CDQ) for yellowfin sole CDQ acceptable biological catch (ABC) reserves in the Bering Sea and Aleutian Islands management area. This action is necessary to allow the 2016 total allowable catch of yellowfin sole in the Bering Sea and Aleutian Islands management area to be harvested.`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `SUPPLEMENTARY INFORMATION:NMFS manages the groundfish fishery in the Bering Sea and Aleutian Islands management area (BSAI) according to the Fishery Management Plan for Groundfish of the Bering Sea and Aleutian Islands Management Area [FMP] prepared by the North Pacific Fishery Management Council under authority of the Magnuson-Stevens Fishery Conservation and Management Act. Regulations governing`
  - OCR: `SUPPLEMENTARY INFORMATION: NMFS manages the groundfish fishery in the Bering Sea and Aleutian Islands management area (BSAI) according to the Fishery Management Plan for Groundfish of the Bering Sea and Aleutian Islands Management Area (FMP) prepared by the North Pacific Fishery Management Council under authority of the Magnuson-Stevens Fishery Conservation and Management Act. Regulations governin`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.98)
  - GT: `DATEs: Eflective October 6, 2016 through December 31, 2016.`
  - OCR: `DATES: Effective October 6, 2016 through December 31, 2016.`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.66)
  - OCR: `FOR FURTHER INFORMATION CONTACT:`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.60)
  - OCR: `Steve Whitney, 907–586–7228.`
- **char_diff** (waga 1): różnica tylko w spacjach/łącznikach (podobieństwo 1.00)
  - GT: `TABLE 11-FINAL 2016 COMMUNITY DEVELOPMENT QUOTA (CDQ) RESERVES, INCIDENTAL CATCH AMOUNTS (ICAS), AND AMENDMENT 80 ALLOCATIONS OF THE ALEUTIAN ISLANDS PACIFIC OCEAN PERCH, AND BSAI FLATHEAD SOLE, ROCK SOLE,AND YELLOWFIN SOLE TACS`
  - OCR: `TABLE 11—FINAL 2016 COMMUNITY DEVELOPMENT QUOTA (CDQ) RESERVES, INCIDENTAL CATCH AMOUNTS (ICAS), AND AMENDMENT 80 ALLOCATIONS OF THE ALEUTIAN ISLANDS PACIFIC OCEAN PERCH, AND BSAI FLATHEAD SOLE, ROCK SOLE, AND YELLOWFIN SOLE TACS`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.98)
  - GT: `The Aleutian Pribilof Island Community Development Association has requested that NMFS exchange 80 mt of flathead sole CDQ reserves for 80 mt of yellowfin sole CDQ ABC reserves under § 679.31[d]. Therefore,in accordance with § 679.31(d). NMFS exchanges 80 mt of flathead sole CDQ reserves for 80 mt of yellowfin sole CDQ ABC reserves in the BSAl. This action also decreases and increases the TACs and`
  - OCR: `The Aleutian Pribilof Island Community Development Association has requested that NMFS exchange 80 mt of flathead sole CDQ reserves for 80 mt of yellowfin sole CDQ ABC reserves under § 679.31(d). Therefore, in accordance with § 679.31(d), NMFS exchanges 80 mt of flathead sole CDQ reserves for 80 mt of yellowfin sole CDQ ABC reserves in the BSAI. This action also decreases and increases the TACs an`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.97)
  - GT: `are 1.617 metric tons (mt), and 16.933 mt as established by the final 2016 and 2017 harvest specifications for groundfish in the BSAI (81 FR 14773, March 18, 2016) and following revision [81 FR 64782. September 21.2016], The 2016 flathead sole and yellowfin sole CDQ ABC reserves are 5,472 mt and 5.719 mt as established by the final 2016 and 2017 harvest specifications for groundfish in the BSAI (8`
  - OCR: `are 1,617 metric tons (mt), and 16,933 mt as established by the final 2016 and 2017 harvest specifications for groundfish in the BSAI (81 FR 14773, March 18, 2016) and following revision (81 FR 64782, September 21, 2016). The 2016 flathead sole and yellowfin sole CDQ ABC reserves are 5,472 mt and 5,719 mt as established by the final 2016 and 2017 harvest specifications for groundfish in the BSAI (`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.98)
  - GT: `Nole: Sector apportionments may not total precisely due to rounding`
  - OCR: `Note: Sector apportionments may not total precisely due to rounding.`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.95)
  - GT: `[Amounts are in metnc tons]`
  - OCR: `[Amounts are in metric tons]`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.92)
  - GT: `TABLE 13-FINAL 2016 AND 2O17 ABC SURPLUS, COMMUNITY DEVELOPMENT QUOTA (CDQ) ABC RESERVES, AND AMENDMFNT 80 ABC RFSERVFS IN THE BSAI FOR EI ATHFAD SOIE.ROCK SOIF. AND YEIIOWFIN SOLE`
  - OCR: `TABLE 13—FINAL 2016 AND 2017 ABC SURPLUS, COMMUNITY DEVELOPMENT QUOTA (CDQ) ABC RESERVES, AND AMENDMENT 80 ABC RESERVES IN THE BSAI FOR FLATHEAD SOLE, ROCK SOLE, AND YELLOWFIN SOLE`
- **split_sentence** (waga 1): zdanie GT rozbite na dwie linie OCR
  - GT: `SUPPLEMENTARY INFORMATION:NMFS manages the groundfish fishery in the Bering Sea and Aleutian Islands management area (BSAI) according to the Fishery Management Plan for Groundfish of the Bering Sea and Aleutian Islands Management Area [FMP] prepared by the North Pacific Fishery Management Council under authority of the Magnuson-Stevens Fishery Conservation and Management Act. Regulations governing`
  - OCR: `Steve Whitney, 907–586–7228. ⏎ SUPPLEMENTARY INFORMATION: NMFS manages the groundfish fishery in the Bering Sea and Aleutian Islands management area (BSAI) according to the Fishery Management Plan for Groundfish of the Bering Sea and Aleutian Islands Management Area (FMP) prepared by the North Pacific Fishery Management Council under authority of the Magnuson-Stevens Fishery Conservation and Manag`
