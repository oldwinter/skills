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

tmp_label_dir=""
cleanup_tmp() {
  if [[ -n "$tmp_label_dir" && -d "$tmp_label_dir" ]]; then
    rm -rf "$tmp_label_dir"
  fi
}
trap cleanup_tmp EXIT

escape_drawtext() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e "s/'/'\\\\''/g" -e 's/:/\\:/g' -e 's/,/\\,/g'
}

probe_dims() {
  local media="$1"
  if [[ ! -f "$media" ]] || ! command -v ffprobe >/dev/null 2>&1; then
    return 1
  fi
  local dims
  dims="$(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "$media" 2>/dev/null | head -n 1 || true)"
  if [[ "$dims" =~ ^([0-9]+),([0-9]+)$ ]]; then
    printf '%s %s\n' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"
    return 0
  fi
  return 1
}

scaled_even_height() {
  local w="$1" h="$2" target_w="$3"
  local out_h
  if [[ "$target_w" == "0" ]]; then
    out_h=$(( (h / 2) * 2 ))
  else
    out_h=$(( (h * target_w + (w / 2)) / w ))
    out_h=$(( ((out_h + 1) / 2) * 2 ))
  fi
  if [[ "$out_h" -lt 2 ]]; then
    out_h=2
  fi
  printf '%s' "$out_h"
}

FILTER_RESULT=""

make_filter() {
  local pane_w="$1"
  local left_label="$2"
  local right_label="$3"
  local divider="$4"
  local before_path="${5:-}"
  local after_path="${6:-}"
  local header_h=44

  if [[ ! "$pane_w" =~ ^[0-9]+$ ]]; then
    echo "Invalid pane_width (must be a non-negative integer): $pane_w" >&2
    exit 2
  fi
  if [[ "$pane_w" != "0" && $(( pane_w % 2 )) -ne 0 ]]; then
    # yuv420p requires even width and height; round odd pane widths (e.g. 375) up to even.
    pane_w=$(( pane_w + 1 ))
  fi

  local font=""
  font="$(find_bold_font || true)"

  local left_scale="" right_scale="" left_pad_h="ih+${header_h}" right_pad_h="ih+${header_h}"
  local d1="" d2=""
  if [[ -n "$before_path" && -n "$after_path" ]] \
     && d1="$(probe_dims "$before_path")" && d2="$(probe_dims "$after_path")"; then
    local w1 h1 w2 h2 sh1 sh2 max_h
    read -r w1 h1 <<< "$d1"
    read -r w2 h2 <<< "$d2"
    sh1="$(scaled_even_height "$w1" "$h1" "$pane_w")"
    sh2="$(scaled_even_height "$w2" "$h2" "$pane_w")"
    max_h="$sh1"
    if [[ "$sh2" -gt "$max_h" ]]; then
      max_h="$sh2"
    fi
    if [[ "$pane_w" != "0" ]]; then
      left_scale="scale=${pane_w}:${sh1}:flags=lanczos,"
      right_scale="scale=${pane_w}:${sh2}:flags=lanczos,"
    else
      left_scale="scale=trunc(iw/2)*2:${sh1},"
      right_scale="scale=trunc(iw/2)*2:${sh2},"
    fi
    local total_h=$(( max_h + header_h ))
    left_pad_h="${total_h}"
    right_pad_h="${total_h}"
  elif [[ "$pane_w" != "0" ]]; then
    # Fallback when inputs are not probeable (e.g. mocked test stubs): even height for yuv420p
    left_scale="scale=${pane_w}:-2:flags=lanczos,"
    right_scale="scale=${pane_w}:-2:flags=lanczos,"
  else
    left_scale="scale=trunc(iw/2)*2:trunc(ih/2)*2,"
    right_scale="scale=trunc(iw/2)*2:trunc(ih/2)*2,"
  fi

  local left_draw=""
  local right_draw=""
  if [[ -n "$font" ]]; then
    if ffmpeg_has_drawtext; then
      local font_esc font_size l_file r_file l_file_esc r_file_esc
      tmp_label_dir="$(mktemp -d "${TMPDIR:-/tmp}/compose-comparison-labels.XXXXXX")"
      l_file="${tmp_label_dir}/left.txt"
      r_file="${tmp_label_dir}/right.txt"
      printf '%s' "$left_label" > "$l_file"
      printf '%s' "$right_label" > "$r_file"
      font_esc="$(escape_drawtext "$font")"
      l_file_esc="$(escape_drawtext "$l_file")"
      r_file_esc="$(escape_drawtext "$r_file")"
      font_size=20
      if [[ "$pane_w" != "0" && "$pane_w" -lt 480 ]]; then
        font_size=16
      fi
      left_draw=",drawtext=fontfile='${font_esc}':textfile='${l_file_esc}':expansion=none:fontcolor=#fecaca:fontsize=${font_size}:x=(w-text_w)/2:y=(${header_h}-text_h)/2"
      right_draw=",drawtext=fontfile='${font_esc}':textfile='${r_file_esc}':expansion=none:fontcolor=#bbf7d0:fontsize=${font_size}:x=(w-text_w)/2:y=(${header_h}-text_h)/2"
    else
      echo "Warning: ffmpeg lacks the drawtext filter; omitting header text labels." >&2
    fi
  else
    echo "Warning: no bold font found; omitting header text labels." >&2
  fi

  FILTER_RESULT="\
[0:v]${left_scale}pad=iw:${left_pad_h}:0:${header_h}:#1e1b18,drawbox=x=0:y=0:w=iw:h=${header_h}:color=#3b1d1e:t=fill${left_draw}[l];\
[1:v]${right_scale}pad=iw:${right_pad_h}:0:${header_h}:#1e1b18,drawbox=x=0:y=0:w=iw:h=${header_h}:color=#143326:t=fill${right_draw}[r];\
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
    make_filter "$pane_w" "$left_label" "$right_label" 6 "$before" "$after"
    ffmpeg -y -i "$before" -i "$after" \
      -filter_complex "$FILTER_RESULT" \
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
    make_filter "$pane_w" "$left_label" "$right_label" 6 "$before" "$after"
    ffmpeg -y -i "$before" -i "$after" \
      -filter_complex "$FILTER_RESULT" \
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
