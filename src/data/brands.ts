const aliases: Record<string, string[]> = {
  Adidas: ["AD", "ADIDAS", "ADISTAR", "SAMBA", "SUPER STAR", "SUPERSTAR"],
  "New Balance": ["NB", "NEW B", "NEW BALANCE"],
  Nike: ["NIKE", "AF1", "FREE METCON", "A BATHING APE", "GUAYO NIKE", "R1 DUNK LOW", "OFF-WHITE", "OFF WHITE"],
  Amiri: ["AMIRI"],
  Jordan: ["JORDAN", "RETRO 1", "GUAYO JORDAN"],
  On: ["ON", "ONRUNNING", "CLOUDTEC"],
  Hoka: ["HOKA"],
  Converse: ["CONVERSE"],
  Vans: ["VANS"],
  Timberland: ["TIMBERLAND"],
  Valentino: ["VALENTINO"],
  "Alexander McQueen": ["ALEXANDER MC", "ALEXANDER MCQUEEN"],
  Bape: ["BAPE"],
  "Dolce & Gabbana": ["DOLCE & GABBANA", "DOLCE GABBANA"],
  "Hugo Boss": ["HUGO BOSS", "HUGO"],
  Puma: ["PUMA"],
  Reebok: ["REEBOK"],
  "Under Armour": ["UNDER ARMOUR", "BOTA UNDER"],
  "Le Coq Sportif": ["LECOQ SPORT", "LE COQ SPORTIF"],
};

export function brandFor(model: string): string {
  const name = model.trim().toUpperCase().replace(/\s+/g, " ");
  for (const [brand, prefixes] of Object.entries(aliases)) {
    if (prefixes.some(prefix => name === prefix || name.startsWith(`${prefix} `))) return brand;
  }
  return "Marca por confirmar";
}
