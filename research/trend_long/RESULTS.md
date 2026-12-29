# Eredmény: NO-GO

A terv az eredmények előtt lett rögzítve (`8d9b340`). Egyik változat sem ment át, egyik díjjal sem.
A 2026. július 1. utáni adatot nem töltöttük le, az érintetlen maradt.

| | A (1-3 nap), OKX | A, KuCoin | B (trend), OKX | B, KuCoin |
|---|---|---|---|---|
| Kötések | 2201 | 2201 | 702 | 702 |
| Nettó hozam, 6,1 év | +25,9% | +20,5% | -31,1% | -32,0% |
| Legnagyobb visszaesés | -55% | -56% | -71% | -71% |
| Sharpe | 0,27 | 0,25 | -0,01 | -0,02 |
| Alfa t (kell: 3) | 0,17 | 0,10 | -0,85 | -0,87 |
| Véletlen coinhoz p (kell: < 0,025) | 0,028 | 0,028 | 0,37 | 0,37 |
| 2023-25 | -33% | -35% | -35% | -35% |
| A 3 legjobb coin nélkül, összegzett eredmény | -17% | -21% | -66% | -67% |
| M37 rangsor p (kell: < 0,05) | 0,71 | 0,71 | 0,29 | 0,29 |
| Teljesült feltétel | 1 / 8 | 1 / 8 | 0 / 8 | 0 / 8 |

Ugyanebben az időszakban a BTC tartása +530% volt (-77% visszaesés), az egyenlően súlyozott top 40-é -14% (-95%).

- **Nincs mérhető alfa.** A nem nulla hozam a piaci kitettségből és néhány coinból jött.
- **A rangsoroló nem segít.** Az A változatnál a véletlen sorrend átlaga jobb is volt (0,030 R az M37 0,024 R-jével szemben).
- **Az A közel volt a 2. feltételhez** (p = 0,028), vagyis a kitörés jobb lehet egy véletlen coinnál, de ez nem érte el a
  küszöböt, és piachoz képest nem marad belőle alfa.
- **A díj nem magyarázza a bukást.** OKX és KuCoin között csak néhány százalékpont az eltérés. Az irreális, csupa maker
  felső becslés A-nál +55%, B-nél -28%.
- 2026 első féléve mindkét változatnál pozitív volt. Ez egyetlen félév, nem ok a szabály enyhítésére.

Részletek: `results/summary.csv`, `results/verdict.csv`, `results/by_year.csv`.

## Futtatás

    python ../binance_ic/download.py   # alapadat, kb. 7 perc
    python fetch_extra.py              # mélypontok és első órák, kb. 5 perc
    pytest
    python trend.py                    # kb. 1 perc

**Ellenőrzés:** mind a 2903 kötés jelét, belépési árát és stopját a nyers gyertyákból, a szimulátor kódja nélkül is
újraszámoltuk. Két kötés tér el (A változat): ezeknél az archívumban adathiány van, ezért a harmadik ismert záróár később jött.
