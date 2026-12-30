import { createElement as h } from 'react'
import { HOME, NEED } from './answers'

export const Need = () => h('span', { className: 'demo-need' }, `${NEED} `, h('a', { href: HOME, target: '_blank', rel: 'noreferrer' }, 'Install freppy'))
