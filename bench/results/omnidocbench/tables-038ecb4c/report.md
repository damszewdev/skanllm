# omnidocbench/tables-038ecb4c

- strona: `jiaocaineedrop_biz-96816.pdf_48.jpg`
- silnik: **cli**, czas: 8.94 s
- CER: **0.0115**, WER: **0.0364**, kolejność: **0.8571**
- linie GT/OCR: 20/22
- nagłówki GT/OCR: 1/4
- testy: 0/0 zaliczone
- błędy: 21 (waga 37)

## Błędy

- **order_violation** (waga 3): linia z dalszej części strony pojawia się przed wcześniejszą
  - GT: `Assault`
  - OCR: `Intentional Torts`
- **order_violation** (waga 3): linia z dalszej części strony pojawia się przed wcześniejszą
  - GT: `Battery`
  - OCR: `Intentional Torts`
- **order_violation** (waga 3): linia z dalszej części strony pojawia się przed wcześniejszą
  - GT: `Battery`
  - OCR: `Assault`
- **order_violation** (waga 3): linia z dalszej części strony pojawia się przed wcześniejszą
  - GT: `False Imprisonment`
  - OCR: `Intentional Torts`
- **order_violation** (waga 3): linia z dalszej części strony pojawia się przed wcześniejszą
  - GT: `False Imprisonment`
  - OCR: `Assault`
- **heading_false** (waga 2): nagłówek w OCR (H5) bez odpowiednika w GT i powtórzony
  - OCR: `##### 1. Intentional Torts`
- **heading_false** (waga 2): nagłówek w OCR (H5) bez odpowiednika w GT
  - OCR: `##### 2. Negligence`
- **heading_false** (waga 2): nagłówek w OCR (H5) bez odpowiednika w GT i powtórzony
  - OCR: `##### 1. Intentional Torts`
- **merged_paragraph** (waga 2): dwa akapity GT sklejone w jedną linię OCR
  - GT: `For example, for battery, I might know that I need a person in the fact pattern to touch another person, so I'm indicating that in my checklist. I can go through the story and think, "Alright, is anyone touching someone else? If so, could that be a battery?" Similarly, trespass requires land or entering the land of another. Is that showing up in the facts? Adding these types of "activating facts' `
  - OCR: `For example, for battery, I might know that I need a person in the fact pattern to touch another person, so I’m indicating that in my checklist. I can go through the story and think, “Alright, is anyone touching someone else? If so, could that be a battery?” Similarly, trespass requires land or entering the land of another. Is that showing up in the facts? Adding these types of “activating facts” `
- **table_content_missing** (waga 2): tabela: 3/12 komórek obecnych
  - GT: `Rule Element | Facts For | Facts Against | Resolution
Self-propelled | Motor scooters have an engine and can move without “manpower" | Can also move with only manpower, meaning the rider can use their feet to get it to move | Which is the predominant use?
Not running on rails | No rails on a motor s`
- **duplicate_block** (waga 2): linia powtórzona 2×
  - OCR: `Intentional Torts`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.36)
  - OCR: `LibreTexts™`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 1.00)
  - GT: `You might notice that there isn't much to talk about with "runs over land.' I mean, a motorized scooter certainly doesn't fly in the air, so this feels obvious. But "self-propelled" seems to have more to discuss! So that means you will likely want to spend more time on the issue of whether a motor scooter is self-propelled than whether it runs over land.`
  - OCR: `You might notice that there isn’t much to talk about with “runs over land.” I mean, a motorized scooter certainly doesn’t fly in the air, so this feels obvious. But “self-propelled” seems to have more to discuss! So that means you will likely want to spend more time on the issue of whether a motor scooter is self-propelled than whether it runs over land.`
- **char_diff** (waga 1): różnica tylko w spacjach/łącznikach (podobieństwo 1.00)
  - GT: `This means that a large part of earning points on your exam is figuring out what issues, or legal problems, to solve.Everyone tackles this in a slightly different way. However, I suggest taking one of the two methods described below and making it your own.`
  - OCR: `This means that a large part of earning points on your exam is figuring out what issues, or legal problems, to solve. Everyone tackles this in a slightly different way. However, I suggest taking one of the two methods described below and making it your own.`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.99)
  - GT: `Speaking of issues, outlining will help you issue spot. You will hear this as a buzzword all around: that you need to "spot the issues" or issue spot.But what does that mean? Remember that a hypothetical is essentially a story. So your job is to read the story and determine the "issues' or questions to solve. A professor may ask you a very directed question, such as "Did Defendant commit murder?",`
  - OCR: `Speaking of issues, outlining will help you issue spot. You will hear this as a buzzword all around: that you need to “spot the issues” or “issue spot.” But what does that mean? Remember that a hypothetical is essentially a story. So your job is to read the story and determine the “issues” or questions to solve. A professor may ask you a very directed question, such as “Did Defendant commit murder`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 1.00)
  - GT: `In doing the outlining that I mentioned above, you can create a mini-outline or attack outline, which is what I just call a checklist. Essentially, it should be a one-page list of the types of law you covered.For example, in a torts class, you are going to cover various types of torts. Therefore, your checklist might look something like this:`
  - OCR: `In doing the outlining that I mentioned above, you can create a mini-outline or “attack outline,” which is what I just call a checklist. Essentially, it should be a one-page list of the types of law you covered. For example, in a torts class, you are going to cover various types of torts. Therefore, your checklist might look something like this:`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 1.00)
  - GT: `For example, for battery, I might know that I need a person in the fact pattern to touch another person, so I'm indicating that in my checklist. I can go through the story and think, "Alright, is anyone touching someone else? If so, could that be a battery?" Similarly, trespass requires land or entering the land of another. Is that showing up in the facts? Adding these types of "activating facts' `
  - OCR: `For example, for battery, I might know that I need a person in the fact pattern to touch another person, so I’m indicating that in my checklist. I can go through the story and think, “Alright, is anyone touching someone else? If so, could that be a battery?” Similarly, trespass requires land or entering the land of another. Is that showing up in the facts? Adding these types of “activating facts” `
- **char_diff** (waga 1): różnica znakowa (podobieństwo 1.00)
  - GT: `Note that this is an incomplete checklist, and the complete version will look different depending on your professor and class. The idea is that if I have this memorized, I can quickly go through the fact pattern to see if any of the torts show up. Part of your checklist might also be to add in activating facts.What I mean by that is, if you are looking for an assault, or a battery, what are you lo`
  - OCR: `Note that this is an incomplete checklist, and the complete version will look different depending on your professor and class. The idea is that if I have this memorized, I can quickly go through the fact pattern to see if any of the torts show up. Part of your checklist might also be to add in “activating facts.” What I mean by that is, if you are looking for an assault, or a battery, what are you`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.05)
  - OCR: `1.5.7`
- **split_sentence** (waga 1): zdanie GT rozbite na dwie linie OCR
  - GT: `NOT outline. Think about how you want to organize your essay. Are all issues created equally? What is your plan to address all issues?`
  - OCR: `LibreTexts™ ⏎ NOT outline. Think about how you want to organize your essay. Are all issues created equally? What is your plan to address all issues?`
- **split_sentence** (waga 1): zdanie GT rozbite na dwie linie OCR
  - GT: `Note that this is an incomplete checklist, and the complete version will look different depending on your professor and class. The idea is that if I have this memorized, I can quickly go through the fact pattern to see if any of the torts show up. Part of your checklist might also be to add in activating facts.What I mean by that is, if you are looking for an assault, or a battery, what are you lo`
  - OCR: `Negligence ⏎ Note that this is an incomplete checklist, and the complete version will look different depending on your professor and class. The idea is that if I have this memorized, I can quickly go through the fact pattern to see if any of the torts show up. Part of your checklist might also be to add in “activating facts.” What I mean by that is, if you are looking for an assault, or a battery,`
