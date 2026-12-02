# omnidocbench/furniture-0234340f

- strona: `page-550c6f8b-929c-46c8-a3b6-264be02d2993.png`
- silnik: **cli**, czas: 5.36 s
- CER: **0.1012**, WER: **0.1051**, kolejność: **1.0**
- linie GT/OCR: 11/16
- nagłówki GT/OCR: 5/5
- testy: 0/0 zaliczone
- błędy: 15 (waga 21)

## Błędy

- **missing_line** (waga 3): linia GT nie występuje w OCR (najbliższa podobna 0.46)
  - GT: `A beast and rider count as one target for purposes of hit location with melee weapons. The rider may declare himself or his steed as the area to be hit-and he may specify`
- **heading_missing** (waga 2): nagłówek GT nie jest nagłówkiem w OCR (jest jako zwykły tekst)
  - GT: `Spears`
- **heading_false** (waga 2): nagłówek w OCR (H2) bez odpowiednika w GT
  - OCR: `## **Spears**`
- **merged_paragraph** (waga 2): dwie linie GT sklejone w jedną linię OCR
  - GT: `The Curved Blade ⏎ Swords built with curving blades maximize the height and full swing advantage granted by being mounted. Characters wielding a saber, scimitar or katana gain a +2D bonus to their weapon skill while mounted.`
  - OCR: `Swords built with curving blades maximize the height and full swing advantage granted by being mounted. Characters wielding a saber, scimitar or katana gain a +2D bonus to their weapon skill while mounted.`
- **merged_paragraph** (waga 2): dwie linie GT sklejone w jedną linię OCR
  - GT: `Spears ⏎ Spears are held over the shoulder and thrust into the target as the mount passes by at speed. The first Strike or Great Strike of an engagement gains +1D to skill, +1 Power and a +1 VA bonus. However, spears used in this manner to achieve this bonus are "dropped" after the Strike. They should rightly be lodged in your opponent's chest as you ride past!`
  - OCR: `Spears are held over the shoulder and thrust into the target as the mount passes by at speed. The first Strike or Great Strike of an engagement gains +1D to skill, +1 Power and a +1 VA bonus. However, spears used in this manner to achieve this bonus are “dropped” after the Strike. They should rightly be lodged in your opponent’s chest as you ride past!`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.40)
  - OCR: `The Rim of the Wheel`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.36)
  - OCR: `Riding and Mounted Combat`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.95)
  - GT: `Attacks from horseback are directed at the head, shoulders, chest and arms of opponents on the ground. The legs cannot be chosen by the target as an available location against a mounted adversary. Choose arms, torso or head.`
  - OCR: `Attacks from horseback are directed at the head, shoulders, chest and arms of opponents on the ground. The legs cannot be chosen by the location against a mounted adversary. Choose arms, torso or head.`
- **char_diff** (waga 1): różnica znakowa (podobieństwo 0.79)
  - GT: `which location. It costs the attacker one success to move from rider to mount. Moving a blow to the head of a mounted rider costs two successes. Moving a blow along the length of the mount costs two successes (from head to haunches, for example).`
  - OCR: `As one target for purposes of hit location the rider may declare himself or his steed as the area to be hit—and he may specify which location. It costs the attacker one success to move from rider to mount. Moving a blow to the head of a mounted rider costs two successes. Moving a blow along the length of the mount costs two successes (from head to haunches, for example).`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.40)
  - OCR: `A beast and rider count with melee weapons.`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.17)
  - OCR: `[Obraz]`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.00)
  - OCR: `535`
- **extra_line** (waga 1): linia OCR bez odpowiednika w GT (najbliższa 0.29)
  - OCR: `Edward Ze (Order 44483214)`
- **split_sentence** (waga 1): zdanie GT rozbite na dwie linie OCR
  - GT: `Swords built with curving blades maximize the height and full swing advantage granted by being mounted. Characters wielding a saber, scimitar or katana gain a +2D bonus to their weapon skill while mounted.`
  - OCR: `The Curved Blade ⏎ Swords built with curving blades maximize the height and full swing advantage granted by being mounted. Characters wielding a saber, scimitar or katana gain a +2D bonus to their weapon skill while mounted.`
- **split_sentence** (waga 1): zdanie GT rozbite na dwie linie OCR
  - GT: `Spears are held over the shoulder and thrust into the target as the mount passes by at speed. The first Strike or Great Strike of an engagement gains +1D to skill, +1 Power and a +1 VA bonus. However, spears used in this manner to achieve this bonus are "dropped" after the Strike. They should rightly be lodged in your opponent's chest as you ride past!`
  - OCR: `Spears ⏎ Spears are held over the shoulder and thrust into the target as the mount passes by at speed. The first Strike or Great Strike of an engagement gains +1D to skill, +1 Power and a +1 VA bonus. However, spears used in this manner to achieve this bonus are “dropped” after the Strike. They should rightly be lodged in your opponent’s chest as you ride past!`
