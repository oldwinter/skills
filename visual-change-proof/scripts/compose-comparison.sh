#!/usr/bin/env bash
set -euo pipefail

# Compose H.264 MP4 recordings and side-by-side BEFORE | AFTER comparison media.
#
# Usage:
#   compose-comparison.sh mp4   <in-video> <out.mp4>
#   compose-comparison.sh video <before-video> <after-video> <out.mp4> [pane_width] [left_label] [right_label]
#   compose-comparison.sh image <before.png> <after.png> <out.png> [pane_width] [left_label] [right_label]
#   compose-comparison.sh verify <file.mp4> [...]

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing required command: $1" >&2
    exit 1
  fi
}

find_bold_font() {
  local candidates=(
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
    "/System/Library/Fonts/Helvetica.ttc"
  )
  for f in "${candidates[@]}"; do
    if [[ -f "$f" ]]; then
      echo "$f"
      return 0
    fi
  done
  if command -v fc-match >/dev/null 2>&1; then
    local matched
    matched="$(fc-match -f '%{file}' 'sans:bold' 2>/dev/null || true)"
    if [[ -n "$matched" && -f "$matched" ]]; then
      echo "$matched"
      return 0
    fi
  fi
  return 1
}

ffmpeg_has_drawtext() {
  ffmpeg -hide_banner -filters 2>/dev/null | awk '$2 == "drawtext" { found = 1 } END { exit !found }'
}

escape_drawtext() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g" -e 's/:/\\:/g'
}

make_filter() {
  local pane_w="$1"
  local left_label="$2"
  local right_label="$3"
  local divider="$4"
  local header_h=44
  local font=""
  font="$(find_bold_font || true)"

  local scale_expr=""
  if [[ "$pane_w" != "0" ]]; then
    # Ensure even height for yuv420p H.264 encoding
    scale_expr="scale=${pane_w}:-2:flags=lanczos,"
  else
    scale_expr="scale=trunc(iw/2)*2:trunc(ih/2)*2,"
  fi

  local left_draw=""
  local right_draw=""
  if [[ -n "$font" ]]; then
    if ffmpeg_has_drawtext; then
      local font_esc l_esc r_esc font_size
      font_esc="$(escape_drawtext "$font")"
      l_esc="$(escape_drawtext "$left_label")"
      r_esc="$(escape_drawtext "$right_label")"
      font_size=20
      if [[ "$pane_w" != "0" && "$pane_w" -lt 480 ]]; then
        font_size=16
      fi
      left_draw=",drawtext=fontfile='${font_esc}':text='${l_esc}':fontcolor=#fecaca:fontsize=${font_size}:x=(w-text_w)/2:y=(${header_h}-text_h)/2"
      right_draw=",drawtext=fontfile='${font_esc}':text='${r_esc}':fontcolor=#bbf7d0:fontsize=${font_size}:x=(w-text_w)/2:y=(${header_h}-text_h)/2"
    else
      echo "Warning: ffmpeg lacks the drawtext filter; omitting header text labels." >&2
    fi
  fi

  printf '%s' "\
[0:v]${scale_expr}pad=iw:ih+${header_h}:0:${header_h}:#1e1b18,drawbox=x=0:y=0:w=iw:h=${header_h}:color=#3b1d1e:t=fill${left_draw}[l];\
[1:v]${scale_expr}pad=iw:ih+${header_h}:0:${header_h}:#1e1b18,drawbox=x=0:y=0:w=iw:h=${header_h}:color=#143326:t=fill${right_draw}[r];\
[l]pad=iw+${divider}:ih:0:0:#44403c[lp];\
[lp][r]hstack=inputs=2:shortest=0[v]"
}

cmd="${1:-}"
shift || true

case "$cmd" in
  mp4)
    require_cmd ffmpeg
    [[ $# -ge 2 ]] || { echo "Usage: $0 mp4 <in-video> <out.mp4>" >&2; exit 2; }
    mkdir -p "$(dirname "$2")"
    ffmpeg -y -i "$1" -vf "scale=trunc(iw/2)*2:trunc(ih/2)*2" \
      -c:v libx264 -pix_fmt yuv420p -crf 20 -movflags +faststart "$2" -loglevel error
    ;;

  video)
    require_cmd ffmpeg
    [[ $# -ge 3 ]] || { echo "Usage: $0 video <before> <after> <out.mp4> [pane_width] [left_label] [right_label]" >&2; exit 2; }
    before="$1"
    after="$2"
    out="$3"
    pane_w="${4:-960}"
    left_label="${5:-BEFORE}"
    right_label="${6:-AFTER}"
    mkdir -p "$(dirname "$out")"
    filter="$(make_filter "$pane_w" "$left_label" "$right_label" 6)"
    ffmpeg -y -i "$before" -i "$after" \
      -filter_complex "$filter" \
      -map "[v]" -c:v libx264 -pix_fmt yuv420p -crf 20 -movflags +faststart "$out" -loglevel error
    ;;

  image)
    require_cmd ffmpeg
    [[ $# -ge 3 ]] || { echo "Usage: $0 image <before.png> <after.png> <out.png> [pane_width] [left_label] [right_label]" >&2; exit 2; }
    before="$1"
    after="$2"
    out="$3"
    pane_w="${4:-960}"
    left_label="${5:-BEFORE}"
    right_label="${6:-AFTER}"
    mkdir -p "$(dirname "$out")"
    filter="$(make_filter "$pane_w" "$left_label" "$right_label" 6)"
    ffmpeg -y -i "$before" -i "$after" \
      -filter_complex "$filter" \
      -map "[v]" -frames:v 1 "$out" -loglevel error
    ;;

  verify)
    require_cmd ffmpeg
    require_cmd ffprobe
    [[ $# -ge 1 ]] || { echo "Usage: $0 verify <file.mp4> [...]" >&2; exit 2; }
    for f in "$@"; do
      if [[ ! -s "$f" ]]; then
        echo "FAIL: missing or empty file: $f" >&2
        exit 1
      fi
      ffmpeg -v error -i "$f" -f null -
      meta="$(ffprobe -v error -show_entries format=duration,size:stream=width,height,codec_name -of compact=p=0:nk=1 "$f" | tr '\n' ' ')"
      echo "OK: $f ($meta)"
    done
    ;;

  *)
    echo "Usage: $0 {mp4|video|image|verify} ..." >&2
    exit 2
    ;;
esac
