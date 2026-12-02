# omnidocbench/furniture-02bb42e4

- strona: `yanbaor2_ey-financial-sustainability-whitepaper.pdf_17.jpg`
- silnik: **direct**, czas: 7.22 s
- CER: **0.0203**, WER: **0.0514**, kolejność: **1.0**
- linie GT/OCR: 13/18
- nagłówki GT/OCR: 2/2
- testy: 0/0 zaliczone
- błędy: 15 (waga 19)

## Błędy

- **missing_line** (waga 3): linia GT nie występuje w OCR (najbliższa podobna 0.53)
  - GT: `Leaders are reluctant to include job reductions in cost-cutting measures, but some have been forced to reduce headcount,`
- **missing_line** (waga 3): linia GT nie występuje w OCR (najbliższa podobna 0.48)
  - GT: `Professor Patricia M.Davidson Vice Chancellor and President of the University of Wollongong, Australia`
- **char_diff** (waga 1): różnica tylko w spacjach/łącznikach (podobieństwo 1.00)
  - GT: `Getting visibility into key cost drivers is a challenge,leading many institutions to engage in tactical cost-cutting exercises rather than working to transform their cost structures. Some of these tactical initiatives include cutting travel budgets, reducing energy bills and tightening spend on consumables by revisiting procurement processes, switching suppliers or renegotiating contracts.`
  - OCR: `Getting visibility into key cost drivers is a challenge, leading many institutions to engage in tactical cost-cutting exercises rather than working to transform their cost structures. Some of these tactical initiatives include cutting travel budgets, reducing energy bills and tightening spend on consumables by revisiting procurement processes, switching suppliers or renegotiating contracts.`
- **char_diff** (waga 1): różnica tylko w spacjach/łącznikach (podobieństwo 1.00)
  - GT: `When considering the best cost reduction strategies, most universities will need to improve their visibility of cost drivers,and in particular to understand which costs are fixed, and which are variable. To streamline cost structures,institutions require access to more granular and up-to-date data on the true costs of running each course and maintaining each center.`
  - OCR: `When considering the best cost reduction strategies, most universities will need to improve their visibility of cost drivers, and in particular to understand which costs are fixed, and which are variable. To streamline cost structures, institutions require access to more granular and up-to-date data on the true costs of running each course and maintaining each center.`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.78)
  - GT: `tenured status and salary costs to lower expenditure. Other approaches to reducing payroll include cutting non-teaching staff through hiring freezes, replacing leavers with more junior staff and merging roles.`
  - OCR: `Leaders are reluctant to include job reductions in cost-cutting measures, but some have been forced to reduce headcount, tenured status and salary costs to lower expenditure. Other approaches to reducing payroll include cutting non-teaching staff through hiring freezes, replacing leavers with more junior staff and merging roles.`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 1.00)
  - GT: `While headcount reductions save money in the short term, leaders are apprehensive about the longer-term costs associated with these measures. Some noted the cultural cost of redundancies, with a loss of morale as remaining staff fear for the safety of their jobs. One Vice Chancellor in Australia said that reducing staff numbers inevitably removed staff who had just been trained or upskilled, creat`
  - OCR: `While headcount reductions save money in the short term, leaders are apprehensive about the longer-term costs associated with these measures. Some noted the cultural cost of redundancies, with a loss of morale as remaining staff fear for the safety of their jobs. One Vice Chancellor in Australia said that reducing staff numbers inevitably removed staff who had just been trained or upskilled, creat`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.93)
  - GT: `Our biggest balance sheet risk is using our reserves for current operational expenses... and with our revenue going down, not generating enough profit to add to our reserves. CFO,Public University,US`
  - OCR: `Our biggest balance sheet risk is using our reserves for current operational expenses... and with our revenue going down, not generating enough profit to add to our reserves.`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.33)
  - OCR: `CFO, Public University, US`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.44)
  - OCR: `Professor Patricia M. Davidson`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.44)
  - OCR: `Vice Chancellor and President`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.48)
  - OCR: `of the University of Wollongong,`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.29)
  - OCR: `Australia`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.02)
  - OCR: `18`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.31)
  - OCR: `How are you balancing the books for a digital future?`
- **split_sentence** (waga 1): zdanie GT rozbite na dwie linie OCR
  - GT: `Our biggest balance sheet risk is using our reserves for current operational expenses... and with our revenue going down, not generating enough profit to add to our reserves. CFO,Public University,US`
  - OCR: `Our biggest balance sheet risk is using our reserves for current operational expenses... and with our revenue going down, not generating enough profit to add to our reserves. ⏎ CFO, Public University, US`
