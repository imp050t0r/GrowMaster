// Slovenian name first; Nepali and Hindi names help customers and searching.
export function marketNames(crop) {
  const names = crop?.market_names;
  return names ? [...new Set([names.ne_latin, names.hi_latin])] : [];
}

export function cropLabel(crop) {
  const names = marketNames(crop).filter((name) => name.toLowerCase() !== crop.name.toLowerCase());
  return names.length ? `${crop.name} (${names.join(", ")})` : crop.name;
}
