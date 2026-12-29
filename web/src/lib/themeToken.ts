/** A colour of styles/tokens.css as a literal, for the map: it takes no CSS variables. A component that has to
 *  follow day and night watches `useNightTheme`. */
export const themeToken = (name: string, fallback: string): string => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback
