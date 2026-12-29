# Long trendkövetés: tesztelési terv

**Állapot: JÓVÁHAGYVA (2026-12-29), rögzítve az első eredmény előtt.**
Későbbi eltérés csak indoklással, külön "Eltérések" részben.

## 1. Hipotézis

Likvid Binance perpetualokon a 20 napos csúcsra törő coinok long oldalon, szoros stoppal,
**többet hoznak, mint a piaci kitettségük és mint egy véletlen coin ugyanazzal a kilépéssel.**

A puszta nyereség nem elég: long stratégia emelkedő piacon tudás nélkül is nyer.

**Honnan jön az ötlet:** a `binance_ic` mérés utólagos elemzéséből, ugyanebből a mintából. A 2020-2026. júniusi
adat ezért már nem független bizonyíték. Ezt a szigorúbb küszöb (t >= 3) részben ellensúlyozza.

## 2. Adat

- Napi gyertyák és tényleges funding a data.binance.vision-ről, 2020. január - 2026. június, kivezetett coinokkal.
- Új igény: napi **nyitó- és mélypontár**, valamint 1 órás gyertya a belépési napokra (késleltetési teszt).
- Univerzum, kizárások, ticker-szétválasztás: változatlanul a `binance_ic/measure.py` szerint (top 40).
- **Érintetlen minta:** 2026. július 1-től. Nem töltjük le, amíg a 6. pont minden feltétele nem teljesül.

## 3. Szabályok

| Elem | Szabály |
|---|---|
| Jel | A napi záróár a legutóbbi 20 nap legmagasabb záróára |
| Belépés | A következő napi nyitón, piaci áron |
| Helyek | Legfeljebb 5 nyitott pozíció, coinonként egy |
| Rangsor | Ha több a jelölt, mint a szabad hely: a magasabb M37 (M_3 + M_7) jön előbb |
| Kezdő stop | Belépési ár - 2 x napi volatilitás (30 napos, a jel napján ismert) |
| Méret | A stopnál elvesző összeg a tőke 1%-a; egy pozíció legfeljebb a tőke 25%-a |
| Teljes kitettség | Legfeljebb 125% (5 x 25%); a teszt ennél több tőkeáttételt nem használ |
| Kivezetés | Zárás az utolsó áron, stopcsúszással |

**Két változat, csak a kilépés tér el:**

- **A (1-3 nap):** kezdő stop, különben zárás a 3. napi zárón.
- **B (trend):** kezdő stop, majd követő stop a belépés óta elért legmagasabb záróár alatt 3 x napi volatilitással.
  Nincs időkorlát.

A kért 1-3 napos tartás és a nagy futások elkapása ellentmondhat egymásnak: A levágja a futást. Ezt méri a két változat.

**Stop teljesülése:** ha a napi mélypont eléri a stopot, a zárás a stopáron történik; ha a nyitó már alatta van, a nyitón.
A követő stop csak napi záráskor változik, ezért napon belüli sorrendet nem kell feltételezni.

**Díj (jóváhagyáskor módosítva: OKX és KuCoin a Binance helyett), alapszintű felhasználó:**

| Tőzsde | Maker | Taker | Forrás (2026-12-29) |
|---|---|---|---|
| OKX | 0,020% | **0,050%** | okx.com/en-eu/fees, Futures fül, "Regular user" |
| KuCoin | 0,020% | **0,060%** | api-futures.kucoin.com/api/v1/contracts/active, mind a 716 USDT-kontraktus |

Minden megbízás piaci áras, ezért **a döntés a taker díjjal számol**, tőzsdénként külön. A maker díj csak tájékoztató
felső becslés: azt feltételezi, hogy minden limitáras belépés és időalapú zárás csúszás nélkül teljesül, ami kitörésnél nem reális.
A mostani díjat a teljes múltra alkalmazzuk.

**Csúszás (feltételezés):** 0,025% belépéskor és időalapú zárásnál, 0,10% stopnál.

**Az árak és a funding továbbra is Binance-adatok.** Az OKX és a KuCoin ára, fundingja és kínálata eltérhet. A 2026. júniusi
top 40-be került 53 coinból 2026 decemberében az OKX-en 7, a KuCoinon 2 nem szerepelt.

## 4. Viszonyítási alapok

1. **Piac:** a napi nettó hozam regressziója a BTC-re és az egyenlően súlyozott top 40-re. A tengelymetszet az alfa.
2. **Véletlen coin:** minden valódi kötés helyére egy aznapi, véletlen top 40-es coin kerül, azonos méretezéssel és
   kilépéssel. 1000 ismétlés, kötésenkénti átlagos nettó R (nyereség / kockáztatott összeg).
3. **Véletlen rangsor:** azokon a napokon, amikor több a jelölt, mint a hely, M37 helyett véletlen választás a jelöltek közül,
   1000 ismétlés.

## 5. Tervezett vizsgálatok

Fő teszt: két változat (A, B). Más beállítás nem választható ki, akkor sem, ha jobb.

Érzékenység, csak stabilitásra: csúcs 10 és 40 nap; kezdő stop 1,5x és 3x; B-nél követő stop 2x és 4x.
Egyszerre egy elem változik.

## 6. Döntési szabály

Egy változat akkor megy tovább, ha **mind** teljesül:

| # | Feltétel | Küszöb |
|---|---|---|
| 1 | Nettó alfa a piachoz képest | pozitív, Newey-West t >= 3,0 (10 késleltetés) |
| 2 | Véletlen coinhoz képest | p < 0,025 (két változat miatt 0,05 / 2) |
| 3 | Időbeli stabilitás | alfa pozitív 7 naptári évből legalább 5-ben, **és** 2023-25 nettó pozitív |
| 4 | Koncentráció | a 3 legjobb coin nélkül is nettó pozitív |
| 5 | Kétszeres költség | nettó pozitív |
| 6 | 1 órás belépési késés | az átlagos R legalább 70%-a megmarad |
| 7 | Legnagyobb visszaesés | legfeljebb 30%, kamatos számítással |
| 8 | Érzékenység | a szomszédos beállítások legalább 3/4-e pozitív alfájú |

A legjobb *napok* kihagyása szándékosan nem feltétel: a stratégia lényege a ritka nagy nyereség. Tájékoztatásul közöljük.

**A rangsoroló külön ítéletet kap:** M37 csak akkor marad, ha p < 0,05 a véletlen rangsorral szemben. Ha a stratégia átmegy, de a
rangsor nem, akkor a legnagyobb forgalmú jelölt kap helyet, és ezt új tesztként kell kezelni.

## 7. Érintetlen minta

Csak átment változatra, rögzített kóddal, **egyszer**. Bukás, ha a nettó alfa negatív, vagy a visszaesés 30% feletti.

**Ez csak cáfolni tud, igazolni nem.** Fél évből t = 2-höz kb. 2,8-as Sharpe kellene. Egy valóban 1,2-es alfa-Sharpe
kb. 80% eséllyel lenne pozitív, a teljesen értéktelen stratégia is 50% eséllyel. Siker után ezért papírkereskedés jön, nem éles tőke.

## 8. Mire elég a minta?

- 6,1 év; a t >= 3 küszöbhöz kb. **1,2-es alfa-Sharpe** kell. Gyengébb, de valódi előnyt a teszt nagy eséllyel elvet.
- A jel átlagosan napi 3,9 coinon jelenik meg, a medián 1, a napok 33%-án nincs. A napok 22%-án van 5-nél több jelölt,
  a rangsor tehát főleg ekkor számít. (Csak jelgyakoriságot néztünk, hozamot nem.)
- A jelek csomósodnak és a coinok együtt mozognak: az 5 pozíció nem 5 független fogadás.

## 9. Ismert korlátok

- A 20 nap, a 2x és 3x stop és az 1% kockázat szokványos kiinduló érték, nem optimum.
- Összeomláskor a stop a feltételezettnél jóval rosszabb áron is teljesülhet.
- A piaci hatást, a likvidációt és a tőzsde kockázatát nem modellezzük.
- Az 1% kockázat 5 pozícióval egyszerre kb. 5% veszteség, csúszás nélkül.

## 10. Programtesztek futtatás előtt

Jövőbeli adat nem változtat korábbi jelet; stop, réses nyitó, 3. napi zárás és kivezetés kézzel számolt példán;
beültetett trend megtalálása; véletlen árakon nincs alfa; a kitettségi korlát sosem sérül.

## 11. Pontosítások a kódoláskor (eredmény előtt)

- A tőzsdénként négy ítélet (A/B x OKX/KuCoin) nem négy független próba: ugyanazok a kötések, csak a díj más.
- A kilépés napján a teljes napi fundingot felszámítjuk.
- A véletlen coin sorsolható ugyanarra a coinra is, amelyet a stratégia választott.
- A 6. feltétel ugyanazokat a kötéseket hasonlítja össze, 1 órával későbbi belépéssel; csak pozitív átlagos R mellett teljesülhet.
- A napi zárón felszabaduló hely már a következő nyitón használható.
