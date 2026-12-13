// 자막을 한 줄짜리 조각으로 나누고, 문장 길이 안에서 각 조각의 시작/끝 프레임을 정한다.
// 단어별 타임스탬프가 없으므로 글자 수 비율로 시간을 나눈다 (말하는 속도가 대체로 일정하다고 본다).

const BREAK_AFTER = /[,;:.!?—]$/;

export function splitSubtitle(text: string, maxChars: number): string[] {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return [];
  const total = words.join(" ").length;
  const count = Math.max(1, Math.ceil(total / maxChars));
  const target = total / count;

  const chunks: string[] = [];
  let current = "";
  for (const word of words) {
    const candidate = current ? `${current} ${word}` : word;
    const tooLong = candidate.length > maxChars;
    const reachedTarget = current.length >= target && chunks.length < count - 1;
    if (current && (tooLong || reachedTarget)) {
      chunks.push(current);
      current = word;
    } else {
      current = candidate;
    }
    // 쉼표/마침표 뒤는 자연스러운 끊는 지점이다.
    if (BREAK_AFTER.test(current) && current.length >= target * 0.6 && chunks.length < count - 1) {
      chunks.push(current);
      current = "";
    }
  }
  if (current) chunks.push(current);
  return chunks;
}

export type TimedChunk = { text: string; from: number; to: number };

export function timeChunks(chunks: string[], durationInFrames: number): TimedChunk[] {
  const totalChars = chunks.reduce((sum, c) => sum + c.length, 0);
  if (totalChars === 0) return [];
  let used = 0;
  return chunks.map((text, index) => {
    const from = Math.round((used / totalChars) * durationInFrames);
    used += text.length;
    const to =
      index === chunks.length - 1 ? durationInFrames : Math.round((used / totalChars) * durationInFrames);
    return { text, from, to };
  });
}
