# Copilot CLI and Claude Code sessions: resume them in terminals that VS Code
# or iTerm2 restores, and start them in the cplt sandbox with all permissions.
#
# Each interactive `copilot`, `claude` or `cplt` session gets a record that a
# normal exit removes. While it runs, a background loop follows the session
# the agent has open, so switching with /new, /clear or /resume is tracked
# too. A terminal closed with the session still running leaves the record
# behind. The first prompt of the next terminal opened in the same directory
# claims the oldest such record whose shell is gone and resumes that session,
# so several terminals in one repository each get their own session back.
#
# cplt has no config key for agent flags, and the agents' own permission
# settings would also apply outside the sandbox, so the cplt wrapper adds
# --allow-all for Copilot and --dangerously-skip-permissions for Claude Code.
# `command cplt`, `command copilot` or `command claude` skips the wrappers;
# CPLT_NO_RESUME=1 turns off resuming.
#
# On work Macs each Copilot session gets its home from the folder it starts
# in (-C, cplt -d, else the current folder): ~/.copilot for work folders, the
# clean home for the rest, as scripts/copilot-home.py decides. --work picks
# the work home for one session, an exported COPILOT_HOME always wins, and
# the record keeps the home, so restoring resumes the session from it.

_agent_sessions_dir=${XDG_STATE_HOME:-$HOME/.local/state}/agent-sessions
_agent_sessions_claude=${CLAUDE_CONFIG_DIR:-$HOME/.claude}
_agent_sessions_observed=$HOME/.cache/agent-sessions
_agent_sessions_scripts=${${(%):-%x}:A:h:h:h}/scripts

# Usage: _agent_session_copilot_home <folder> [work]
# Sets REPLY to the Copilot home for a session started in folder, and fails
# with a message when the folder's context cannot be read.
_agent_session_copilot_home() {
  emulate -L zsh
  local profile_file=$HOME/.config/dotfiles/profile profile
  REPLY=
  if [[ -n $COPILOT_HOME ]]; then
    REPLY=$COPILOT_HOME
    return 0
  fi
  # Without a profile, on personal Macs, or with --work, the session uses
  # ~/.copilot; anything else, including an invalid profile, goes to the
  # script, which classifies the folder or reports the error.
  [[ -e $profile_file || -L $profile_file ]] && profile=$(<$profile_file 2>/dev/null)
  if [[ -n $2 || $profile == personal ]] || [[ ! -e $profile_file && ! -L $profile_file ]]; then
    REPLY=$HOME/.copilot
    return 0
  fi
  REPLY=$(python3 "$_agent_sessions_scripts/copilot-home.py" -- "$1") && [[ -n $REPLY ]]
}

# Usage: _agent_session_record_home <record>
# Sets REPLY to the Copilot home kept in a record's ninth line. Records from
# before homes were kept used the home the shell had then.
_agent_session_record_home() {
  emulate -L zsh
  local line
  REPLY=
  [[ -f $1 ]] && { repeat 8 IFS= read -r line; IFS= read -r REPLY } < "$1"
  [[ -n $REPLY ]] || REPLY=${COPILOT_HOME:-$HOME/.copilot}
}

# Prints when a process started, which tells a live shell apart from a later
# process that reuses its PID.
_agent_session_started() {
  emulate -L zsh
  print -r -- ${=$(ps -o lstart= -p $1 2>/dev/null)}
}

# Prints descendant process IDs and their start times, in epoch seconds.
_agent_session_descendants() {
  emulate -L zsh
  zmodload zsh/datetime
  local -x LC_ALL=C
  local pid ppid started epoch
  local -a queue
  local -A children starts
  ps -A -o pid= -o ppid= -o lstart= | while read -r pid ppid started; do
    children[$ppid]+=" $pid"
    starts[$pid]=$started
  done
  queue=($1)
  while (( $#queue )); do
    pid=$queue[1]
    shift queue
    for ppid in ${=children[$pid]}; do
      strftime -r -s epoch '%a %b %e %T %Y' "$starts[$ppid]" || continue
      print -r -- "$ppid $epoch"
      queue+=($ppid)
    done
  done
}

_agent_session_process_matches() {
  emulate -L zsh
  zmodload zsh/datetime
  local -x LC_ALL=C
  local started=$(_agent_session_started "$1") epoch
  [[ -n $started ]] || return 1
  strftime -r -s epoch '%a %b %e %T %Y' "$started" || return 1
  (( epoch == $2 ))
}

# Claude Code keeps sessions/<pid>.json with the session a process has open.
# Copilot logs "Registering foreground session: <id>" to
# logs/process-<time>-<pid>.log whenever a process starts, resumes or
# switches to a session, so the last such line names the current session.
# Older versions without that line are followed through inuse.<pid>.lock,
# which Copilot keeps in the folder of each session a process creates or
# writes to; of those, the one changed last is current. Writes the ID to
# <marker>.current. A hook observation also works before the first poll.
_agent_session_capture() {
  emulate -L zsh -o extended_glob
  zmodload -F zsh/stat b:zstat
  local marker=$1 agent=$2 mode=${3:-live} pid started sampled=0 stamp lock file current
  local activity newest=0 tmp home
  local -a locks logs mtime match fallback
  local -A starts
  [[ -f $marker ]] || return 1
  _agent_session_record_home "$marker"
  home=$REPLY
  if [[ -f $marker.pids ]]; then
    {
      IFS= read -r sampled
      if [[ $sampled =~ '^[0-9]+([.][0-9]+)?$' ]]; then
        while read -r pid started; do
          [[ $pid == <-> && $started == <-> ]] && starts[$pid]=$started
        done
      fi
    } < "$marker.pids"
  fi
  if [[ $agent == claude ]]; then
    for pid in ${(k)starts}; do
      file=$_agent_sessions_claude/sessions/$pid.json
      [[ -f $file ]] || continue
      [[ $mode == live ]] || _agent_session_process_matches "$pid" "$starts[$pid]" || continue
      zstat -F %s.%N -A mtime +mtime -- "$file" || continue
      (( mtime[1] >= starts[$pid] && mtime[1] <= sampled )) || continue
      [[ "$(<$file)" =~ '"sessionId": *"([0-9a-f-]+)"' ]] && current=$match[1]
    done
  elif (( $#starts )); then
    # The log's creation timestamp must belong to the sampled process
    # generation. A later process reusing its PID has a different prefix.
    logs=("$home"/logs/process-*-(${~${(j:|:)${(k)starts}}})(|.<->).log(N.om))
    for file in $logs; do
      [[ ${file:t} =~ '^process-([0-9]+)-([0-9]+)(\.[0-9]+)?\.log$' ]] || continue
      stamp=$match[1] pid=$match[2]
      (( stamp / 1000.0 >= starts[$pid] && stamp / 1000.0 <= sampled )) || continue
      current=${${"$(grep -h 'Registering foreground session: ' "$file" | tail -n 1)"}##*: }
      _agent_session_is_uuid "$current" && break
    done
    if ! _agent_session_is_uuid "$current"; then
      current=
      locks=("$home"/session-state/*/inuse.(${~${(j:|:)${(k)starts}}}).lock(N))
      for lock in $locks; do
        pid=${${lock:t}#inuse.}
        pid=${pid%.lock}
        [[ $mode == live ]] || _agent_session_process_matches "$pid" "$starts[$pid]" || continue
        zstat -F %s.%N -A mtime +mtime -- "$lock" || continue
        (( mtime[1] >= starts[$pid] && mtime[1] <= sampled )) || continue
        for file in $lock ${lock:h}/events.jsonl(N); do
          zstat -F %s.%N -A mtime +mtime -- $file 2>/dev/null || continue
          (( mtime[1] >= newest )) || continue
          newest=$mtime[1]
          current=${${lock:h}:t}
        done
      done
    fi
  fi
  file=$_agent_sessions_observed/${marker:t}
  fallback=("$marker.current" "$file")
  [[ -f $file && $file -nt $marker.current ]] && fallback=("$file" "$marker.current")
  for file in "${fallback[@]}"; do
    _agent_session_is_uuid "$current" && break
    [[ -f $file ]] && IFS= read -r current < "$file"
  done
  _agent_session_is_uuid "$current" && [[ -f $marker ]] || return 1
  activity=$marker
  for file in "$marker.current" "$marker.pids" "$_agent_sessions_observed/${marker:t}"; do
    [[ -f $file && $file -nt $activity ]] && activity=$file
  done
  # A follower orphaned by a hangup can still be capturing while the next
  # terminal restores, so each process writes its own temporary file;
  # a shared one could be emptied after the other had moved it into place.
  zmodload zsh/system
  tmp=$marker.current.tmp.$sysparams[pid]
  print -r -- "$current" > "$tmp" || return 1
  [[ $mode == live ]] || touch -r "$activity" "$tmp" || return 1
  command mv -- "$tmp" "$marker.current" || { rm -f -- "$tmp"; return 1 }
  # Observing the selected session hands ownership to the new record.
  [[ -z $_agent_session_resume_claim ]] || rm -f -- "$_agent_session_resume_claim"
  return 0
}

_agent_session_follow() {
  emulate -L zsh
  zmodload zsh/datetime
  local marker=$1 shell=$2 agent=$3 interval attempts=0
  local -a pids
  while [[ -f $marker ]] && kill -0 $shell 2>/dev/null; do
    pids=(${(f)"$(_agent_session_descendants $shell)"})
    print -rl -- "$EPOCHREALTIME" "${pids[@]}" > "$marker.pids.tmp" &&
      command mv -- "$marker.pids.tmp" "$marker.pids"
    interval=${AGENT_SESSION_FOLLOW_INTERVAL:-5}
    if ! _agent_session_capture "$marker" "$agent" && (( attempts++ < 10 )); then
      interval=0.1
    fi
    sleep "$interval"
  done
}

_agent_session_is_uuid() {
  emulate -L zsh -o extended_glob
  [[ $1 == [0-9a-f](#c8)-[0-9a-f](#c4)-[0-9a-f](#c4)-[0-9a-f](#c4)-[0-9a-f](#c12) ]]
}

# Sets REPLY to the session ID in an agent's arguments. Returns 0 for an
# existing session, 2 for a new one that needs --session-id, 3 for a session
# only the follower can name, and 1 when the run is not an interactive
# session that can be resumed by ID.
_agent_session_claude_id() {
  emulate -L zsh
  local arg prev value continued
  REPLY=
  for arg in "$@"; do
    case $prev in
      -r|--resume|--session-id) _agent_session_is_uuid $arg && value=$arg ;;
    esac
    case $arg in
      -p|--print|--bg|--background|--desktop|--cloud|--cloud=*) return 1 ;;
      -c|--continue|-r|--resume|--from-pr|--from-pr=*|--fork-session) continued=1 ;;
      --resume=*|--session-id=*) _agent_session_is_uuid ${arg#*=} && value=${arg#*=} ;;
    esac
    prev=$arg
  done
  if [[ -n $value ]]; then
    REPLY=$value
    return 0
  fi
  [[ -n $continued ]] && return 3
  REPLY=${(L)$(uuidgen)}
  return 2
}

_agent_session_copilot_id() {
  emulate -L zsh
  local arg value prev selected
  REPLY=
  for arg in "$@"; do
    case $prev in
      -r|--resume|--session-id)
        [[ $arg != -* ]] && value=$arg
        ;;
    esac
    case $arg in
      -p|--prompt|--prompt=*|--connect|--connect=*|--acp|--server) return 1 ;;
      -r|--resume|--continue|--session-id) selected=1 ;;
      --resume=*|--session-id=*) selected=1; value=${arg#*=} ;;
    esac
    prev=$arg
  done
  if [[ -n $value ]] && _agent_session_is_uuid $value; then
    REPLY=$value
    return 0
  fi
  [[ -n $selected ]] && return 3
  REPLY=${(L)$(uuidgen)}
  return 2
}

# Usage: _agent_session_hung_up <fd>
# Succeeds when the terminal on fd has been closed, as it then rejects
# writes. Open terminals ignore the NUL written.
_agent_session_hung_up() {
  emulate -L zsh
  zmodload zsh/system 2>/dev/null || return 1
  ! syswrite -o $1 $'\0' 2>/dev/null
}

_agent_session_forget() {
  emulate -L zsh
  local marker=$1
  rm -f -- "$marker" "$marker.current" "$marker.current.tmp" "$marker".current.tmp.<->(N) "$marker.pids" "$marker.pids.tmp" \
    "$_agent_sessions_observed/${marker:t}"
}

_agent_session_expired() {
  emulate -L zsh
  zmodload zsh/datetime
  zmodload -F zsh/stat b:zstat
  local -a mtime
  zstat -A mtime +mtime -- "$1" 2>/dev/null || return 1
  (( EPOCHSECONDS - mtime[1] >= 7 * 86400 ))
}

# Usage: _agent_session_run <command> <agent> <command args> -- <agent args>
# Runs the agent itself, or puts `--` and the permission flag before the
# agent's arguments for cplt. REPLY names the new record if a hangup kept it.
# Copilot runs with the home in _agent_session_home when restoring, else the
# one its start folder chooses, or the work home when _agent_session_work is set.
_agent_session_run() {
  emulate -L zsh
  local launcher=$1 agent=$2 sep id tracked marker follower ret tty fd arg model folder resolved best resuming session_id_arg prev
  local home start
  shift 2
  sep=${@[(i)--]}
  local -a launcher_args=("${@[1,sep-1]}") agent_args=("${@[sep+1,-1]}")
  local -a context_args home_args
  local -x DOTFILES_AGENT_SESSION= DOTFILES_AGENT_KIND=$agent

  if [[ $agent == copilot ]]; then
    home=$_agent_session_home
    if [[ -z $home ]]; then
      # The session starts in Copilot's -C folder, else cplt's project folder.
      start=$PWD prev=
      if [[ $launcher == cplt ]]; then
        for arg in "${launcher_args[@]}"; do
          [[ $prev == (-d|--project-dir) ]] && start=$arg
          [[ $arg == --project-dir=* ]] && start=${arg#*=}
          prev=$arg
        done
        prev=
      fi
      for arg in "${agent_args[@]}"; do
        [[ $arg == -- ]] && break
        [[ $prev == -C ]] && start=$arg
        prev=$arg
      done
      prev=
      [[ $start == /* ]] || start=$PWD/$start
      _agent_session_copilot_home "$start" $_agent_session_work || return 1
      home=$REPLY
    fi
    # Copilot reads ~/.agents/skills only without COPILOT_HOME, so the wrapper
    # never exports it for the work home, and leaves an exported one as it is.
    # A restore uses its recorded home, not another exported one.
    if [[ $home == "$HOME/.copilot" ]]; then
      [[ -n $_agent_session_home && -n ${COPILOT_HOME+set} ]] && local +x COPILOT_HOME= && unset COPILOT_HOME
    elif [[ $home != "$COPILOT_HOME" ]]; then
      local -x COPILOT_HOME=$home
      [[ $launcher == cplt ]] && home_args=(--pass-env COPILOT_HOME --allow-write-state "$home")
    fi
  fi

  # Resume selectors must leave model selection to the saved session.
  for arg in "${agent_args[@]}"; do
    case $prev in
      --session-id)
        [[ $arg == -* ]] || session_id_arg=$arg
        prev=
        continue
        ;;
    esac
    case $arg in
      -r|--resume|--resume=*|--continue) resuming=1 ;;
      --session-id) prev=$arg ;;
      --session-id=*) session_id_arg=${arg#*=} ;;
      --) break ;;
    esac
  done
  if [[ -n $session_id_arg ]] && _agent_session_is_uuid "$session_id_arg" \
      && [[ -f $home/session-state/$session_id_arg/events.jsonl ]]; then
    resuming=1
  fi
  if [[ $agent == copilot && -z $_agent_session_restoring && -z $resuming ]]; then
    local DOTFILES_COPILOT_MODEL= model_config=$HOME/.config/dotfiles/copilot-models.zsh
    local -A DOTFILES_COPILOT_MODELS
    if [[ -e $model_config || -L $model_config ]]; then
      if ! source "$model_config"; then
        print -u2 -- "Error: could not load $model_config."
        return 1
      fi
    fi
    model=${DOTFILES_COPILOT_MODEL:-}
    for folder in "${(@k)DOTFILES_COPILOT_MODELS}"; do
      resolved=${folder:A}
      if [[ ${PWD:A} == "$resolved" || ${PWD:A} == "${resolved%/}/"* ]]; then
        if (( ${#resolved} > ${#best} )); then
          best=$resolved
          model=${DOTFILES_COPILOT_MODELS[$folder]}
        fi
      fi
    done
    for arg in "${agent_args[@]}"; do
      case $arg in
        --) break ;;
        --model|--model=*) model=; break ;;
      esac
    done
    # Copilot reapplies --model when /resume switches sessions, but an
    # organization default model beats COPILOT_MODEL, so --model is the only
    # way a local default takes effect.
    [[ -z $model ]] || agent_args=(--model "$model" "${agent_args[@]}")
  fi

  if [[ $launcher == cplt && $agent == copilot ]]; then
    _agent_session_copilot_id "${launcher_args[@]}" "${agent_args[@]}"
  else
    _agent_session_${agent}_id "${agent_args[@]}"
  fi
  case $? in
    0) id=$REPLY tracked=1 ;;
    2) id=$REPLY tracked=1; agent_args=(--session-id "$id" "${agent_args[@]}") ;;
    3) tracked=1 ;;
  esac
  if [[ -n $tracked ]] && mkdir -p "$_agent_sessions_dir"; then
    # Named per launch, so a claimed record is never recreated under the
    # name another restored terminal may be about to claim.
    marker=$_agent_sessions_dir/${(L)$(uuidgen)}
    print -r -- "${PWD:A}"$'\n'"$launcher"$'\n'"${(j: :)${(q)launcher_args[@]}}"$'\n'$$$'\n'"$(_agent_session_started $$)"$'\n'"$id"$'\n'"$agent"$'\n'"${TERM_PROGRAM:-unknown}"$'\n'"$home" > "$marker"
    DOTFILES_AGENT_SESSION=${marker:t}
    context_args=(--pass-env DOTFILES_AGENT_SESSION --pass-env DOTFILES_AGENT_KIND)
    _agent_session_follow "$marker" $$ $agent </dev/null >/dev/null 2>&1 &!
    follower=$!
    for fd in 1 2 0; do
      [[ -t $fd ]] && { tty=$fd; break }
    done
  fi
  # The always block also runs when Ctrl-C ends the agent and the function.
  # When the terminal closes, it hangs up the agent, which may exit normally
  # before zsh is hung up, for example when iTerm2 runs zsh under login.
  {
    if [[ $launcher != cplt ]]; then
      command $agent "${agent_args[@]}"
    elif [[ $agent == claude ]]; then
      command cplt "${launcher_args[@]}" "${context_args[@]}" "${home_args[@]}" -- --dangerously-skip-permissions "${agent_args[@]}"
    else
      command cplt "${launcher_args[@]}" "${context_args[@]}" "${home_args[@]}" -- --allow-all "${agent_args[@]}"
    fi
    ret=$?
  } always {
    [[ -n $follower ]] && kill $follower 2>/dev/null
    REPLY=
    if [[ -n $marker ]]; then
      _agent_session_capture "$marker" "$agent" restore
      if [[ -n $tty ]] && _agent_session_hung_up $tty; then
        REPLY=$marker
      else
        _agent_session_forget "$marker"
      fi
      rm -f -- "$marker.pids" "$marker.pids.tmp"
    fi
  }
  return ret
}

if (( $+commands[copilot] )); then
  copilot() {
    emulate -L zsh
    local _agent_session_work arg
    local -a args
    # --work before any -- picks the work home; Copilot itself never sees it.
    for arg in "$@"; do
      if [[ $arg == -- ]] || (( ${args[(I)--]} )); then
        args+=("$arg")
      elif [[ $arg == --work ]]; then
        _agent_session_work=1
      else
        args+=("$arg")
      fi
    done
    case $args[1] in
      app|help|update|version|completion|-h|--help|-v|--version)
        command copilot "${args[@]}"
        ;;
      login|init|config|workflow|sessions|memories|plugin|mcp|skill|instruction|lsp|sandbox)
        _agent_session_copilot_home "$PWD" $_agent_session_work || return 1
        if [[ $REPLY == "$HOME/.copilot" ]]; then
          command copilot "${args[@]}"
        else
          COPILOT_HOME=$REPLY command copilot "${args[@]}"
        fi
        ;;
      *) _agent_session_run copilot copilot -- "${args[@]}" ;;
    esac
  }
fi

if (( $+commands[claude] )); then
  claude() {
    emulate -L zsh
    case $1 in
      agents|attach|auth|auto-mode|config|doctor|gateway|import|install|logs|mcp|migrate-installer|plugin|plugins|purge|respawn|rm|setup-token|stop|kill|ultrareview|update|upgrade|-h|--help|-v|--version)
        command claude "$@"
        ;;
      *) _agent_session_run claude claude -- "$@" ;;
    esac
  }
fi

if (( $+commands[cplt] )); then
  # Agent-specific arguments only go to Copilot and Claude Code: the agent is
  # --agent, else sandbox.agent from cplt's config, else Copilot when it is on
  # PATH, as cplt auto-detects it first. Any word before -- that is not an
  # option value is a cplt subcommand, which runs unchanged.
  cplt() {
    emulate -L zsh
    local arg agent prev sep help line _agent_session_work
    local -a match args
    local -A value_flags
    # --work before -- picks Copilot's work home; cplt itself never sees it.
    sep=${@[(i)--]}
    for arg in "${@[1,sep-1]}"; do
      [[ $arg == --work ]] && _agent_session_work=1 || args+=("$arg")
    done
    set -- "${args[@]}" "${@[sep,-1]}"
    sep=${@[(i)--]}
    help=$(command cplt --help) || {
      print -u2 -- "Error: could not read cplt options."
      return 1
    }
    for line in ${(f)help}; do
      if [[ $line =~ '^[[:space:]]*((-[[:alnum:]]), )?(--[a-z0-9-]+) <' ]]; then
        value_flags[$match[3]]=1
        [[ -n $match[2] ]] && value_flags[$match[2]]=1
      fi
    done
    [[ -n $value_flags[--agent] ]] || {
      print -u2 -- "Error: could not identify value-taking cplt options."
      return 1
    }
    for arg in "${@[1,sep-1]}"; do
      if [[ -n $prev ]]; then
        [[ $prev == --agent ]] && agent=$arg
        prev=
        continue
      fi
      case $arg in
        -h|--help|-V|--version|[^-]*)
          command cplt "$@"
          return
          ;;
        --agent=*) agent=${arg#--agent=} ;;
      esac
      [[ -n $value_flags[$arg] ]] && prev=$arg
    done
    if [[ -z $agent ]]; then
      agent=$(command cplt config get sandbox.agent 2>/dev/null)
      [[ -z $agent ]] && (( $+commands[copilot] )) && agent=copilot
    fi
    if [[ $agent == (copilot|claude) ]]; then
      _agent_session_run cplt $agent "${@[1,sep-1]}" -- "${@[sep+1,-1]}"
    else
      command cplt "$@"
    fi
  }
fi

# VS Code's hidden restored terminals keep its unsized default of 80x30.
_agent_session_displayed() {
  emulate -L zsh
  [[ $TERM_PROGRAM == vscode ]] || return 0
  [[ $LINES != 30 || $COLUMNS != 80 ]]
}

_agent_session_stop_waiting() {
  emulate -L zsh
  unset _agent_session_waiting
  local i
  if (( $+parameters[zsh_scheduled_events] )); then
    for (( i=$#zsh_scheduled_events; i > 0; --i )); do
      [[ $zsh_scheduled_events[i] == *:_agent_session_retry ]] && sched -$i
    done
  fi
  (( $+functions[add-zle-hook-widget] )) || return 0
  add-zle-hook-widget -d line-pre-redraw _agent_session_resume_on_redraw
  add-zle-hook-widget -d line-finish _agent_session_stop_waiting
}

_agent_session_retry() {
  emulate -L zsh
  zle && zle _agent_session_resume_on_redraw
  [[ -n $_agent_session_waiting ]] && sched +1 _agent_session_retry
  return 0
}

_agent_session_resume_on_redraw() {
  emulate -L zsh
  [[ -z $BUFFER ]] && _agent_session_displayed || return 0
  zle -I
  _agent_session_resume </dev/tty
}

# Sets REPLY to the newest of file $1 and the activity files of record $2.
_agent_session_latest() {
  local file
  REPLY=$1
  for file in "$2.current" "$_agent_sessions_observed/${2:t}"; do
    [[ -f $file && $file -nt $REPLY ]] && REPLY=$file
  done
}

# Sets REPLY to the session record $1 last followed, or to empty if none.
_agent_session_followed() {
  local file=$_agent_sessions_observed/${1:t}
  REPLY=
  [[ -f $1.current ]] && IFS= read -r REPLY < "$1.current"
  if [[ -f $file && ( ! -f $1.current || $file -nt $1.current ) ]]; then
    IFS= read -r REPLY < "$file"
  fi
}

# Record $1, claimed as $2, is superseded when another record holds session $3
# and is in use or was active later, so each session comes back at most once,
# from the terminal that used it last.
_agent_session_superseded() {
  emulate -L zsh -o extended_glob
  local f=$1 claim=$2 id=$3 g base gid pid started activity
  _agent_session_latest "$claim" "$f"
  activity=$REPLY
  for g in "$_agent_sessions_dir"/^*.*(N.) "$_agent_sessions_dir"/*.<->(N.); do
    base=${g%.<->}
    [[ $g == "$claim" || ${base:t} == "${f:t}" ]] && continue
    _agent_session_is_uuid "${base:t}" || continue
    pid= started= gid=
    { IFS= read -r; IFS= read -r; IFS= read -r; IFS= read -r pid
      IFS= read -r started; IFS= read -r gid } < "$g"
    _agent_session_followed "$base"
    [[ -n $REPLY ]] && gid=$REPLY
    [[ $gid == "$id" ]] || continue
    # Another terminal is resuming it.
    [[ $g != "$base" ]] && kill -0 ${g:e} 2>/dev/null && return 0
    [[ $g == "$base" && $pid == <-> ]] && kill -0 $pid 2>/dev/null &&
      [[ -z $started || $started == "$(_agent_session_started $pid)" ]] && return 0
    _agent_session_latest "$g" "$base"
    [[ $REPLY -nt $activity ]] && return 0
  done
  return 1
}

_agent_session_resume() {
  emulate -L zsh -o extended_glob
  add-zsh-hook -d precmd _agent_session_resume
  _agent_session_stop_waiting
  [[ -t 0 && -z $CPLT_NO_RESUME && -z $__CPLT_WRAPPED && -d $_agent_sessions_dir ]] || return
  local f cwd launcher line pid started claim id agent app home activity file owner ret=0
  local _agent_session_resume_claim _agent_session_home
  # Automatic restores leave model selection to the saved session.
  local _agent_session_restoring=1
  local -a launcher_args resume claims
  for file in "$_agent_sessions_dir"/*.*(N.m+6); do
    f=${file:h}/${${file:t}%%.*}
    _agent_session_is_uuid "${f:t}" || continue
    [[ -f $f ]] && continue
    claims=("$f".<->(N.))
    owner=
    for claim in $claims; do
      kill -0 ${claim:e} 2>/dev/null && owner=1
    done
    [[ -n $owner ]] && continue
    case ${${file:t}#*.} in
      current|current.tmp|current.tmp.<->|pids|pids.tmp|<->)
        rm -f -- "$file" "$_agent_sessions_observed/${f:t}"
        ;;
    esac
  done
  for f in "$_agent_sessions_dir"/^*.*(N.Om); do
    cwd= launcher= line= pid= started= id= agent= app= home=
    { IFS= read -r cwd; IFS= read -r launcher; IFS= read -r line; IFS= read -r pid
      IFS= read -r started; IFS= read -r id; IFS= read -r agent
      IFS= read -r app; IFS= read -r home } < "$f"
    # Records from before homes were kept used the home the shell had then.
    [[ -n $home ]] || home=${COPILOT_HOME:-$HOME/.copilot}
    [[ $pid == <-> ]] && kill -0 $pid 2>/dev/null &&
      [[ -z $started || $started == "$(_agent_session_started $pid)" ]] && continue
    _agent_session_latest "$f" "$f"
    activity=$REPLY
    if _agent_session_expired "$activity"; then
      _agent_session_forget "$f"
      continue
    fi
    [[ $cwd == "${PWD:A}" ]] || continue
    [[ -z $app || $app == "${TERM_PROGRAM:-unknown}" ]] || continue
    [[ $launcher == (copilot|claude|cplt) && $agent == (copilot|claude) ]] &&
      (( $+functions[$launcher] )) || continue
    if ! _agent_session_displayed; then
      zmodload zsh/zle
      autoload -Uz add-zle-hook-widget
      add-zle-hook-widget line-pre-redraw _agent_session_resume_on_redraw
      add-zle-hook-widget line-finish _agent_session_stop_waiting
      zmodload -F zsh/sched b:sched
      _agent_session_waiting=1
      sched +1 _agent_session_retry
      return
    fi
    # SIGHUP can end zsh before its always block runs. The saved process
    # IDs still identify the final session in logs left by the dead agent.
    if [[ -f $f.pids ]]; then
      _agent_session_capture "$f" "$agent" restore
    fi
    claim=$f.$$
    command mv -- "$f" "$claim" 2>/dev/null || continue
    _agent_session_followed "$f"
    [[ -n $REPLY ]] && id=$REPLY
    if ! _agent_session_is_uuid "$id"; then
      rm -f -- "$claim"
      _agent_session_forget "$f"
      continue
    fi
    if _agent_session_superseded "$f" "$claim" "$id"; then
      rm -f -- "$claim"
      _agent_session_forget "$f"
      continue
    fi
    if [[ $agent == claude ]]; then
      if [[ -z $(print -r -- "$_agent_sessions_claude"/projects/*/$id.jsonl(N[1])) ]]; then
        rm -f -- "$claim"
        _agent_session_forget "$f"
        continue
      fi
      print -P "%F{cyan}Resuming Claude Code session $id%f"
      resume=(--resume "$id")
    else
      if [[ ! -f $home/session-state/$id/events.jsonl ]]; then
        rm -f -- "$claim"
        _agent_session_forget "$f"
        continue
      fi
      print -P "%F{cyan}Resuming Copilot session $id%f"
      resume=(--resume="$id")
      _agent_session_home=$home
    fi
    _agent_session_resume_claim=$claim
    REPLY=
    {
      if [[ $launcher == cplt ]]; then
        [[ -n $line ]] && launcher_args=("${(Q@)${(z)line}}")
        # Resume the followed session, not the original picker or selection.
        launcher_args=("${(@)launcher_args:#(--resume|--resume=*|--continue)}")
        # Keep the recorded agent even if cplt's default has changed since.
        (( ${launcher_args[(I)--agent|--agent=*]} )) || launcher_args=(--agent $agent "${launcher_args[@]}")
        cplt "${launcher_args[@]}" -- "${resume[@]}"
      else
        $launcher "${resume[@]}"
      fi
      ret=$?
    } always {
      if [[ -f $claim ]] && (( ret && ret != 130 )) && [[ -z $REPLY || ! -f $REPLY ]]; then
        if command mv -- "$claim" "$f"; then
          print -u2 -- "Error: could not resume $agent session $id (exit $ret); its record was kept."
        else
          print -u2 -- "Error: could not restore the resume record; it remains at $claim."
        fi
      else
        rm -f -- "$claim"
        _agent_session_forget "$f"
      fi
    }
    return ret
  done
}

if [[ -o interactive ]]; then
  autoload -Uz add-zsh-hook
  add-zsh-hook precmd _agent_session_resume
fi
