# omnidocbench/lists-06bec611

- strona: `page-37a801d0-4422-4ddb-8b45-73b259396212.png`
- silnik: **cli**, czas: 9.6 s
- CER: **0.0633**, WER: **0.1466**, kolejność: **1.0**
- linie GT/OCR: 11/11
- nagłówki GT/OCR: 1/1
- testy: 0/0 zaliczone
- błędy: 8 (waga 14)

## Błędy

- **missing_line** (waga 3): linia GT nie występuje w OCR (najbliższa podobna 0.33)
  - GT: `Generate , where $w_ { 1 } , w _{ 2 } \sim \mathcal { N } ( 0 , I _{ d _ { i } } ) , \quad ( i = 0 , 1 , 2 , 3`
- **missing_line** (waga 3): linia GT nie występuje w OCR (najbliższa podobna 0.15)
  - GT: `)$.`
- **merged_paragraph** (waga 2): dwie linie GT sklejone w jedną linię OCR
  - GT: `4 Numerical result ⏎ In this section, we undertake a numerical verification of the asymptotic normality for the initial Bayes estimator and the adaptive Bayes estimators and in Theorem 3.1 of Section 3. Firstly, I will describe the setting of the simulation, including the algorithms for initial and adaptive Bayes estimators, as well as the execution environment. Additionally, I will address the cr`
  - OCR: `In this section, we undertake a numerical verification of the asymptotic normality for the initial Bayes estimator and the adaptive Bayes estimators , and in Theorem 3.1 of Section 3. Firstly, I will describe the setting of the simulation, including the algorithms for initial and adaptive Bayes estimators, as well as the execution environment. Additionally, I will address the crucial aspect of det`
- **merged_paragraph** (waga 2): dwie linie GT sklejone w jedną linię OCR
  - GT: `)$. ⏎ Accept as with probability for . Otherwise, discard .`
  - OCR: `Accept as with probability for . Otherwise, discard .`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 1.00)
  - GT: `In this section, we undertake a numerical verification of the asymptotic normality for the initial Bayes estimator and the adaptive Bayes estimators and in Theorem 3.1 of Section 3. Firstly, I will describe the setting of the simulation, including the algorithms for initial and adaptive Bayes estimators, as well as the execution environment. Additionally, I will address the crucial aspect of deter`
  - OCR: `In this section, we undertake a numerical verification of the asymptotic normality for the initial Bayes estimator and the adaptive Bayes estimators , and in Theorem 3.1 of Section 3. Firstly, I will describe the setting of the simulation, including the algorithms for initial and adaptive Bayes estimators, as well as the execution environment. Additionally, I will address the crucial aspect of det`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.35)
  - OCR: `Generate , where , ( ).`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.04)
  - OCR: `12`
- **split_sentence** (waga 1): zdanie GT rozbite na dwie linie OCR
  - GT: `In this section, we undertake a numerical verification of the asymptotic normality for the initial Bayes estimator and the adaptive Bayes estimators and in Theorem 3.1 of Section 3. Firstly, I will describe the setting of the simulation, including the algorithms for initial and adaptive Bayes estimators, as well as the execution environment. Additionally, I will address the crucial aspect of deter`
  - OCR: `4 Numerical result ⏎ In this section, we undertake a numerical verification of the asymptotic normality for the initial Bayes estimator and the adaptive Bayes estimators , and in Theorem 3.1 of Section 3. Firstly, I will describe the setting of the simulation, including the algorithms for initial and adaptive Bayes estimators, as well as the execution environment. Additionally, I will address the `
