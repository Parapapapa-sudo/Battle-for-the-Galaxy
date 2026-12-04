# Промпты для генерации арта фракций

Стиль-референс: вертикальная колонка флота (4 класса кораблей друг над другом: перехватчик → фрегат → эсминец → флагман), эмблема фракции в левом верхнем углу, космический фон с туманностью и планетой, глянцевый sci-fi концепт-арт, высокая детализация.

Общий шаблон промпта флота (EN):

> Vertical lineup of four spaceship classes of one faction fleet, from small sleek interceptor at top to massive capital ship at bottom, unified faction design language and color scheme, faction emblem in top-left corner, deep space background with nebula and planet, glossy sci-fi concept art, highly detailed, 2:3 aspect

Общий шаблон эмблемы:

> Faction emblem logo, flat heraldic sci-fi insignia, centered on dark background, clean vector style, glowing accents, high contrast

## Фракции

### Астрийский Конкордат (helion) — серебро + золото, орёл
- Fleet: `...imperial military fleet, silver-white hulls with gold trim and eagle insignia, disciplined angular design, blue engine glow...`
- Emblem: `golden eagle with spread wings holding a vertical sword, imperial military insignia`

### Вольная Лига (azimuth) — золото + белый, компас
- Fleet: `...mercantile league fleet, white and gold civilian-military hybrid ships, elegant curved hulls, trade clan markings...`
- Emblem: `golden compass rose star inside a ring, guild insignia`

### Пепельный Предел (cinder) — чёрный + красный, шрам/череп
- Fleet: `...raider fleet of welded scrap and captured ships, black hulls with red war paint, jagged aggressive silhouettes...`
- Emblem: `red jagged scar-shard symbol, warband mark, aggressive asymmetry`

### Синод Эонов (lumen) — фиолетовый + чёрный, кольцо
- Fleet: `...ancient high-tech fleet, obsidian hulls with violet energy veins, ring-shaped drives, mysterious alien elegance...`
- Emblem: `violet ringed planet with glowing core, scientific order sigil`

### Тёмный картель (dark_cartel) — графит + рубин, шеврон
- Fleet: `...covert cartel fleet, matte graphite stealth hulls, minimal running lights, smuggler modifications...`
- Emblem: `silver double chevron with red gem, criminal syndicate brand`

### Гелиос (helios) — золото + сияние, звезда
- Fleet: `...solar cult fleet, radiant gold mirror-like hulls, sun-sail elements, brilliant white-gold engine light...`
- Emblem: `eight-rayed radiant golden star with bright core, solar order insignia`

### Красный синдикат (red_syndicate) — красный + чёрный, молот
- Fleet: `...revolutionary fleet, brutalist red-and-black warships, heavy armor plating, propaganda star markings...`
- Emblem: `red war hammer with star and wings, revolutionary faction banner`

### Хранители Завесы (veil_keepers) — серебро-голубой, звезда-игла
- Fleet: `...void sentinel fleet, pale silver-blue hulls, needle-like spires, ghostly dim glow, silent and ancient...`
- Emblem: `pale four-pointed star-needle inside a dim halo ring, watcher sigil`

### Пираты (pirates) — серый + алый, сабли
- Fleet: `...pirate flotilla of patched-together ships, mismatched plates, red recognition stripes, menacing silhouettes...`
- Emblem: `crossed boarding sabres under a skull, pirate crew mark`

## Куда складывать результат

- Флоты/корабли: `assets/images/enemies/<код врага>/N.jpg` (1024×1024 JPEG ≈85%).
- Эмблемы: `assets/icons/factions/<код>.svg|png` (сейчас там векторные заглушки — заменяйте файлом с тем же именем).
