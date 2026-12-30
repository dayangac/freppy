import { Answer } from './Answer'

// For a failed build that has no layout to open a tab on.
export default function Short({ build }: { build: string }) {
  return <Answer key={build} body={{ build_id: build }} latest={{ build_id: build, candidate_id: 'none' }} />
}
