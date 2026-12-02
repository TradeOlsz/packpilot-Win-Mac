PACKPILOT v77.7 – wydanie źródłowe

Program automatyzuje analizę zamówień i uzupełnianie wagi oraz gabarytów
w formularzach Apilo. Użytkownik nadal sam zatwierdza utworzenie przesyłek.

DANE
- Lokalna baza produktów i reguł znajduje się w folderze ApiloAutomat
  w katalogu użytkownika (produkty.db).
- Przy aktualizacji zachowaj istniejący plik produkty.db.
- Profile pojedynczych produktów i zapamiętane reguły dokładnych zestawów
  są przechowywane oddzielnie.

URUCHOMIENIE ZE ŹRÓDEŁ
- Wymagany Python oraz zależności: ttkbootstrap, customtkinter, Pillow.
- Uruchom source/Apilo_Automat_v9_chrome/apilo_automat.py.
- Rozszerzenie Chrome znajduje się w folderze chrome_extension.

UWAGA
To archiwum zawiera źródła i konfigurację budowania. EXE/DMG oraz pełna
integracja z Apilo muszą być zbudowane i sprawdzone na docelowym systemie.
Przy aktualizacji nie usuwaj folderu ApiloAutomat ani pliku produkty.db.
