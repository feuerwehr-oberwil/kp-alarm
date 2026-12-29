import brand from '../../../brand.json'

/** The name, from the one file that holds it. */
export { brand }

/** The pages of the phone apps in the stores; null until an app has one, then no button points there. */
export const STORES: { android: string | null; ios: string | null } = { android: null, ios: null }
