# omnidocbench/columns-083a6ecb

- strona: `newspaper_2a6b4fa088699701a6fa9ccecfb5c25d_6.jpg`
- silnik: **cli**, czas: 11.99 s
- CER: **0.0277**, WER: **0.0991**, kolejność: **1.0**
- linie GT/OCR: 14/16
- nagłówki GT/OCR: 5/5
- testy: 0/0 zaliczone
- błędy: 12 (waga 13)

## Błędy

- **merged_paragraph** (waga 2): dwa akapity GT sklejone w jedną linię OCR
  - GT: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a not-warranted 12-month finding to the Federal Register by September 30, 2016 (In re: Endangered Species Act Section 4 Deadline Litigation, No.10-377 (EGS]. MDL Docket No. 2165 (D.D.C. May 10, 2011]l. f`
  - OCR: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a not-warranted 12-month finding to the Federal Register by September 30, 2016 (In re: Endangered Species Act Section 4 Deadline Litigation, No. 10–377 (EGS), MDL Docket No. 2165 (D.D.C. May 10, 2011)), `
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.98)
  - GT: `Recently. the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T_A. Conrad as A. melanoides is not the same species that was described by Minton ef al (2003]. Therefore, we cannot with any Certainty determine the status of either the entity that Conrad [1B34] first described as A. melanoides, or `
  - OCR: `Recently, the Service's Alabama Ecological Services Field Office learned that a specimen at the Museum of Comparative Zoology in Boston, Massachusetts, identified by T.A. Conrad as A. melanoides is not the same species that was described by Minton et al. (2003). Therefore, we cannot with any certainty determine the status of either the entity that Conrad (1834) first described as A. melanoides , o`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.01)
  - OCR: `69430`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.27)
  - OCR: `Federal Register / Vol. 81, No. 194 / Thursday, October 6, 2016 / Rules and Regulations`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `The Act only allows listing of "species" as defined under Section 16]-that is,recognized species, subspecies, or distinct population segments of vertebrates. Based on our review of the best available scientific and commercial information,and in light of the best available scientific information regarding taxonomic uncertainty described above, we conclude that the black mudalia is not currently a r`
  - OCR: `The Act only allows listing of "species" as defined under Section 3(16)—that is, recognized species, subspecies, or distinct population segments of vertebrates. Based on our review of the best available scientific and commercial information, and in light of the best available scientific information regarding taxonomic uncertainty described above, we conclude that the black mudalia is not currently`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a not-warranted 12-month finding to the Federal Register by September 30, 2016 (In re: Endangered Species Act Section 4 Deadline Litigation, No.10-377 (EGS]. MDL Docket No. 2165 (D.D.C. May 10, 2011]l. f`
  - OCR: `As a result of the Service's 2011 multidistrict litigation settlement with the Center for Biological Diversity and WildEarth Guardians, the Service is required to submit a proposed listing rule or a not-warranted 12-month finding to the Federal Register by September 30, 2016 (In re: Endangered Species Act Section 4 Deadline Litigation, No. 10–377 (EGS), MDL Docket No. 2165 (D.D.C. May 10, 2011)), `
- **char_diff** (waga 1): różnica tylko w spacjach/łącznikach (podobieństwo 0.98)
  - GT: `Highlands Tiger Beetle (Cicindela highlandensis)`
  - OCR: `Highlands Tiger Beetle ( Cicindela highlandensis )`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.98)
  - GT: `November 21, 1991 [56 FR 58804]. when we assigned the species an LPN of 2. In the October 30, 2001.CNOR (66 FR 54808], we changed the LPN for the Highlands tiger beetle from 2 to 5, because the immediacy of threats to the species' scrub habitat had decreased with the acquisition of scrub habitat by the State of Florida and conservation groups. On May 11, 2004, the Service received a petition dated`
  - OCR: `November 21, 1991 (56 FR 58804), when we assigned the species an LPN of 2. In the October 30, 2001, CNOR (66 FR 54808), we changed the LPN for the Highlands tiger beetle from 2 to 5, because the immediacy of threats to the species' scrub habitat had decreased with the acquisition of scrub habitat by the State of Florida and conservation groups. On May 11, 2004, the Service received a petition date`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `The Highlands tiger beetle is elongate with an oval shape and bulging eyes, and is one of the smallest [7.09.5 mm] [0.280.37 in] tiger beetles in the United States. As is typical of other tiger beetles, adult Highlands tiger beetles a reactive diurnal predators that use their keen vision to detect movement of small arthropods and run quickly to capture prey with their well-developed mandibles (jaw`
  - OCR: `The Highlands tiger beetle is elongate with an oval shape and bulging eyes, and is one of the smallest (7.0–9.5 mm) (0.28–0.37 in) tiger beetles in the United States. As is typical of other tiger beetles, adult Highlands tiger beetles are active diurnal predators that use their keen vision to detect movement of small arthropods and run quickly to capture prey with their well-developed mandibles (j`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `The Highlands tiger beetle occurs primarily in open sandy patches of Florida scrub habitat on the Lake Wales Ridge in Highlands and Polk Counlies. The Lake Wales Ridge is one of the largest and oldest Florida scrub ecosystems. The harsh environment on the Lake Wales Ridge is characterized by hot weather, nutrient-poor sandy soils, and (historically] frequent willdfires. The Highlands tiger beetle `
  - OCR: `The Highlands tiger beetle occurs primarily in open sandy patches of Florida scrub habitat on the Lake Wales Ridge in Highlands and Polk Counties. The Lake Wales Ridge is one of the largest and oldest Florida scrub ecosystems. The harsh environment on the Lake Wales Ridge is characterized by hot weather, nutrient-poor sandy soils, and (historically) frequent wildfires. The Highlands tiger beetle i`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.98)
  - GT: `High-quality habitat for the species is primarily scrub or sandhill having natural or management-created interior patches with a high percent of open sand (greater than 50 percent] that is continuous or connected to adjacenl open patches by lightly disturbed trails or paths. The known extant range of the Highlands tiger beetle exists in ihe core of the suitable [scrub] habitat in the central and s`
  - OCR: `High-quality habitat for the species is primarily scrub or sandhill having natural or management-created interior patches with a high percent of open sand (greater than 50 percent) that is continuous or connected to adjacent open patches by lightly disturbed trails or paths. The known extant range of the Highlands tiger beetle exists in the core of the suitable (scrub) habitat in the central and s`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 1.00)
  - GT: `The following summary is based on information contained in our files. The Highlands tiger beetle is narrowly distributed and restricted to areas of bare sand within scrub and sandhill on ancient sand dunes of the Lake Wales Ridge in Polk and Highlands Counlies. Florida. Adult tiger beetles have been found in 56 of the total 71 sites surveyed at the core of the Lake Wales Ridge. In 2004-2005 survey`
  - OCR: `The following summary is based on information contained in our files. The Highlands tiger beetle is narrowly distributed and restricted to areas of bare sand within scrub and sandhill on ancient sand dunes of the Lake Wales Ridge in Polk and Highlands Counties, Florida. Adult tiger beetles have been found in 56 of the total 71 sites surveyed at the core of the Lake Wales Ridge. In 2004–2005 survey`
