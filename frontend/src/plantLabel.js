// Seed screens show what is grown first (crop and agronomic type), then the commercial cultivar.
export function plantLabel({ crop, variety, agronomic_type: type }) {
  return { primary: type ? `${crop} → ${type}` : crop, secondary: variety ? `Sorta: ${variety}` : "" };
}

export function plantText(item) {
  if (!item.agronomic_type) return [item.crop, item.variety].filter(Boolean).join(" · ");
  const { primary, secondary } = plantLabel(item);
  return [primary, secondary].filter(Boolean).join(" · ");
}
