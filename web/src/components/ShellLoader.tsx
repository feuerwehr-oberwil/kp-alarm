import { cx } from '../lib/cx'
import s from './ShellLoader.module.css'

const SHELL = 'M534 550 C477 519 454 441 487 360 C515 290 580 245 636 262 C691 271 724 311 721 362 C718 418 673 471 625 480 C579 490 539 471 527 431 C515 394 538 345 572 325 C608 302 639 318 650 341 C665 373 641 407 615 411 C591 415 570 390 595 371'

/** Something is on its way. `surface`: large, for a whole page. */
export const ShellLoader = ({ size = 'inline' }: { size?: 'inline' | 'surface' }) => (
  <svg className={cx(s.loader, size === 'surface' && s.surface)} viewBox="480 245 270 315" fill="none" stroke="currentColor" strokeWidth={14} strokeLinecap="round" aria-hidden>
    <path d={SHELL} pathLength={100} opacity={0.12} />
    <path d={SHELL} pathLength={100} className={s.trail} />
  </svg>
)
