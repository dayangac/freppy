import { createElement, isValidElement, type ElementType, type ReactNode } from 'react'
import * as real from 'react/jsx-runtime'
import { NEED } from './answers'
import { Need } from './Need'

export { Fragment } from 'react/jsx-runtime'

type Props = Record<string, unknown>
type Make = (type: ElementType, props: Props, key?: string) => ReactNode
const isNeed = (c: unknown) => c === NEED || (isValidElement(c) && c.type === Need)

// The page shows a refusal where it shows errors. Here it is a plain note with a link instead.
export function noted(type: ElementType, props: Props): Props {
  if (props.error === NEED) return { ...props, error: createElement(Need), onRetry: undefined }
  const { children } = props
  const list = Array.isArray(children)
  if (!(list ? children.some(isNeed) : isNeed(children))) return props
  if (typeof type !== 'string') return props.kind === 'fault' ? { ...props, kind: 'info', title: undefined, children: createElement(Need) } : props
  return {
    ...props,
    children: list ? children.map((c, i) => (c === NEED ? createElement(Need, { key: `need ${i}` }) : c)) : createElement(Need),
    ...(typeof props.className === 'string' && { className: props.className.replace(/\bproblem\b/, 'dim') }),
    ...(props.role === 'alert' && { role: 'status' }),
  }
}

export const jsx: Make = (type, props, key) => real.jsx(type, noted(type, props), key)
export const jsxs: Make = (type, props, key) => real.jsxs(type, noted(type, props), key)
