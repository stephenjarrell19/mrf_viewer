import os
import re  # Added for search functionality
import shutil
import sys
from collections import deque  # For implementing the chunk cache
from pathlib import Path
from typing import List, Optional, Tuple  # Added Dict for cache

try:
    from pygments import highlight
    from pygments.formatters.terminal256 import Terminal256Formatter
    from pygments.lexers import JsonLexer

    PYGMENTS_AVAILABLE = True
except ImportError:
    PYGMENTS_AVAILABLE = False

# Attempt to import styling libraries
try:
    import colorama
    from colorama import Fore, Style

    # Initialize colorama
    colorama.init(autoreset=True)
    COLORAMA_AVAILABLE = True
except ImportError:
    COLORAMA_AVAILABLE = False

# Try to import pyfiglet for ASCII art text
try:
    import pyfiglet

    PYFIGLET_AVAILABLE = True
except ImportError:
    PYFIGLET_AVAILABLE = False

# Try to import rich for enhanced terminal formatting
try:
    from rich import box
    from rich.console import Console, Group
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    console = Console()
    RICH_AVAILABLE = True
except ImportError:
    RICH_AVAILABLE = False

# Initialize readline if available
try:
    import readline

    READLINE_AVAILABLE = True
except ImportError:
    READLINE_AVAILABLE = False


if os.name == "nt":  # Windows
    import msvcrt

    def get_key():
        """Get a single keypress from the user on Windows."""
        ch = msvcrt.getch()
        if ch == b"\xe0" or ch == b"\x00":  # Arrow or function key prefix
            ch2 = msvcrt.getch()
            if ch2 == b"M":  # Right arrow
                return "right"
            elif ch2 == b"K":  # Left arrow
                return "left"
            return ch2.decode()
        return ch.decode()

else:  # POSIX (Linux, macOS)
    import termios
    import tty

    def get_key():
        """Get a single keypress from the user without requiring Enter."""
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                ch = sys.stdin.read(2)
                if ch == "[C":
                    return "right"
                elif ch == "[D":
                    return "left"
                return ch
            return ch
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


DEFAULT_CHUNK_SIZE_BYTES = 2048  # Default number of bytes to read at a time
MIN_CHUNK_SIZE_BYTES = 64
MAX_CHUNK_SIZE_BYTES = 1024 * 1024  # 1MB max chunk to avoid printing too much
CHUNK_CACHE_SIZE = 20  # Number of chunks to cache

# Cache for storing recently viewed chunks
chunk_cache = {}  # Dict of filepath -> deque of (offset, raw_bytes, decoded_string)


def get_matching_dirs(text):
    """Get list of directories and files matching the input text."""
    # Expand the ~ character if present
    if "~" in text:
        text = os.path.expanduser(text)

    # Get directory part and file prefix
    if os.path.isdir(text):
        dir_path = text
        prefix = ""
    else:
        dir_path = os.path.dirname(text) or "."
        prefix = os.path.basename(text)

    # Ensure dir_path exists
    if not os.path.isdir(dir_path):
        return dir_path, prefix, []

    # Get matching directories and files
    try:
        all_entries = os.listdir(dir_path)
        matches = []

        for entry in all_entries:
            if entry.startswith(prefix):
                full_path = os.path.join(dir_path, entry)
                # Add a trailing slash for directories to make them visually distinct
                if os.path.isdir(full_path):
                    matches.append(entry + os.sep)
                else:
                    matches.append(entry)

        return dir_path, prefix, sorted(matches)
    except PermissionError:
        return dir_path, prefix, []


def path_completer(text, state):
    """Tab completion function for directory paths."""
    # If this is the first state (state=0), compute the matches
    if state == 0:
        dir_path, prefix, matches = get_matching_dirs(text)

        # Store matches for later use
        path_completer.matches = matches
        path_completer.current_text = text

        # If there are multiple matches and this is the first tab press, display them
        if len(matches) > 1:
            # Print on a new line
            print("\n")

            # Format and colorize the output if possible
            max_len = max([len(m) for m in matches]) if matches else 0
            col_width = max_len + 2  # Add some padding
            try:
                term_width = os.get_terminal_size().columns
            except OSError:
                term_width = 80  # Fallback
            num_cols = max(1, term_width // col_width)

            # Organize matches into rows for display
            rows = [matches[i : i + num_cols] for i in range(0, len(matches), num_cols)]

            for row in rows:
                for item in row:
                    # Check if item is a directory (ends with separator)
                    if item.endswith(os.sep):
                        # Use color codes if available in the terminal
                        try:
                            # Blue color for directories
                            print(f"\033[94m{item}\033[0m".ljust(col_width), end="")
                        except (IOError, OSError):  # Removed unused 'e' variable
                            print(f"{item}".ljust(col_width), end="")
                    else:
                        print(f"{item}".ljust(col_width), end="")
                print()  # New line after each row

            # Re-display the prompt
            print(
                f"\nEnter the path to the folder containing JSON files: {text}",
                end="",
                flush=True,
            )

    # If there's a match, return it
    if state < len(path_completer.matches):
        # Format the match to include the directory path
        match = path_completer.matches[state]
        if os.path.dirname(text):
            formatted_match = os.path.join(os.path.dirname(text), match)
        else:
            formatted_match = match

        # Don't add a trailing slash since get_matching_dirs already includes it for directories
        return formatted_match

    return None


# Initialize static variables for the completer
path_completer.matches = []
path_completer.current_text = ""


def protected_input(prompt):
    """
    A simpler approach to create a prompt that can't be deleted:
    1. Prints the prompt
    2. Gets input separately
    3. Ensures prompt is not deletable by using a simpler technique
    """
    # Just print the prompt and get input - the simplest approach that works reliably
    print(prompt, end="", flush=True)

    # Use the standard input method
    user_input = input()

    return user_input


def get_folder_path_from_user() -> Optional[Path]:
    """Prompts the user for a folder path and validates it with enhanced styling."""
    # Set up tab completion
    if READLINE_AVAILABLE:
        readline.set_completer_delims(" \t\n;")
        readline.set_completer(path_completer)
        if "libedit" in readline.__doc__:
            # macOS uses libedit
            readline.parse_and_bind("bind ^I rl_complete")
        else:
            # Linux and other platforms
            readline.parse_and_bind("tab: complete")

    # Use a simpler approach - just print the prompt as a separate operation
    if RICH_AVAILABLE:
        console.print("[bold green]Input folder path:[/bold green]")
        console.print("", end="")
        sys.stdout.flush()
        folder_path_str = input().strip()
    elif COLORAMA_AVAILABLE:
        print(f"{Fore.GREEN}Input folder path:{Style.RESET_ALL}")
        print(f"{Fore.GREEN}> {Style.RESET_ALL}", end="", flush=True)
        folder_path_str = input().strip()
    else:
        print("Input folder path:")
        print("> ", end="", flush=True)
        folder_path_str = input().strip()

    while True:
        try:
            if not folder_path_str:
                print_styled_message("Path cannot be empty. Please try again.", "error")
                # Re-prompt without repeating the header section
                if RICH_AVAILABLE:
                    console.print("[bold green]Input folder path:[/bold green]")
                    console.print("> ", end="")
                    sys.stdout.flush()
                    folder_path_str = input().strip()
                elif COLORAMA_AVAILABLE:
                    print(f"{Fore.GREEN}Input folder path:{Style.RESET_ALL}")
                    print(f"{Fore.GREEN}> {Style.RESET_ALL}", end="", flush=True)
                    folder_path_str = input().strip()
                else:
                    print("Input folder path:")
                    print("> ", end="", flush=True)
                    folder_path_str = input().strip()
                continue

            # Expand ~ to user's home directory
            if "~" in folder_path_str:
                folder_path_str = os.path.expanduser(folder_path_str)

            folder_path = Path(folder_path_str).resolve()  # Resolve to absolute path

            if not folder_path.exists():
                print_styled_message(
                    f"The path '{folder_path}' does not exist.", "error"
                )
            elif not folder_path.is_dir():
                print_styled_message(
                    f"The path '{folder_path}' is not a directory.", "error"
                )
            else:
                # Clean up readline
                if READLINE_AVAILABLE:
                    readline.set_completer(None)
                return folder_path
        except Exception as e:
            print_styled_message(
                f"An unexpected error occurred while processing the path: {e}", "error"
            )

        if RICH_AVAILABLE:
            console.print(
                "[bold yellow]Try entering a different path? (y/n):[/bold yellow] ",
                end="",
            )
            sys.stdout.flush()
            retry = input().strip().lower()
        elif COLORAMA_AVAILABLE:
            print(
                f"{Fore.YELLOW}Try entering a different path? (y/n): {Style.RESET_ALL}",
                end="",
                flush=True,
            )
            retry = input().strip().lower()
        else:
            print("Try entering a different path? (y/n): ", end="", flush=True)
            retry = input().strip().lower()

        if retry != "y":
            # Clean up readline
            readline.set_completer(None)
            return None

        # Re-prompt for a new path
        if RICH_AVAILABLE:
            console.print("[bold green]Input folder path:[/bold green]")
            console.print("> ", end="")
            sys.stdout.flush()
            folder_path_str = input().strip()
        elif COLORAMA_AVAILABLE:
            print(f"{Fore.GREEN}Input folder path:{Style.RESET_ALL}")
            print(f"{Fore.GREEN}> {Style.RESET_ALL}", end="", flush=True)
            folder_path_str = input().strip()
        else:
            print("Input folder path:")
            print("> ", end="", flush=True)
            folder_path_str = input().strip()


def find_json_files(folder_path: Path) -> list[Path]:
    """Finds all .json files in the specified folder."""
    if not folder_path or not folder_path.is_dir():
        return []

    json_files = sorted([f for f in folder_path.glob("*.json") if f.is_file()])
    return json_files


def decode_bytes(byte_sequence: bytes) -> str:
    """
    Decodes a byte sequence as UTF-8, replacing errors.
    This is crucial because a chunk might end mid-multi-byte-character.
    """
    return byte_sequence.decode("utf-8", errors="replace")


def search_entire_file(
    filepath: Path, search_text: str, show_progress: bool = False
) -> int:
    """
    Searches the entire file for occurrences of search_text and returns the count.
    Uses a chunked reading approach with progress bar for better UX on large files.
    """
    try:
        # Get file size for progress reporting
        try:
            file_size = filepath.stat().st_size
            if file_size == 0:
                return 0
        except OSError as e:
            print_styled_message(f"Could not get file size: {e}", "error")
            return 0

        # For small files (< 5MB), just read the whole thing
        if file_size < 5 * 1024 * 1024 and not show_progress:
            with open(filepath, "rb") as f:
                content_bytes = f.read()
                content = decode_bytes(content_bytes)
                pattern = re.compile(re.escape(search_text))
                matches = pattern.findall(content)
                return len(matches)

        # For larger files or when explicitly requested, use chunked approach with progress bar
        match_count = 0
        chunk_size = min(1024 * 1024, file_size // 100)  # 1MB or 1/100 of file
        chunk_size = max(64 * 1024, chunk_size)  # At least 64KB

        current_pos = 0
        pattern = re.compile(re.escape(search_text))

        # Setup progress tracking
        if show_progress:
            if RICH_AVAILABLE:
                progress = console.status("[bold green]Searching...[/bold green]")
                progress.start()
            else:
                chunk_counter = 0
                print("")  # Starting new line for progress

        try:
            with open(filepath, "rb") as f:
                while current_pos < file_size:
                    # Update progress
                    if show_progress:
                        progress_percent = min(100, int(current_pos * 100 / file_size))
                        if RICH_AVAILABLE:
                            progress.update(
                                "Searching... {progress_percent}% ({current_size}/{total_size})".format(
                                    progress_percent=progress_percent,
                                    current_size=format_file_size(current_pos),
                                    total_size=format_file_size(file_size),
                                )
                            )
                        elif COLORAMA_AVAILABLE:
                            # Clear line and show progress
                            print(
                                f"\r{Fore.GREEN}Searching: {Fore.YELLOW}[{'=' * (progress_percent // 2)}{' ' * (50 - progress_percent // 2)}] {progress_percent}%{Style.RESET_ALL}",
                                end="",
                            )
                        else:
                            chunk_counter += 1
                            print(
                                f"\rSearching: [{('=' * (progress_percent // 2)).ljust(50)}] {progress_percent}%",
                                end="",
                            )

                    # Read a chunk
                    f.seek(current_pos)
                    chunk_bytes = f.read(chunk_size)
                    if not chunk_bytes:
                        break

                    # Decode and search
                    try:
                        decoded_chunk = decode_bytes(chunk_bytes)
                        chunk_matches = pattern.findall(decoded_chunk)
                        match_count += len(chunk_matches)
                    except UnicodeDecodeError:
                        # Handle decode errors by skipping
                        pass
                    except Exception as e:
                        # Log other errors but continue
                        if show_progress:
                            print_styled_message(
                                f"Warning: Error processing chunk: {e}", "warning"
                            )

                    # Move to next chunk, with small overlap to catch matches at chunk boundaries
                    overlap = min(len(search_text) * 2, chunk_size // 10)
                    current_pos += chunk_size - overlap

            # Complete the progress display
            if show_progress:
                if RICH_AVAILABLE:
                    progress.stop()
                elif COLORAMA_AVAILABLE:
                    print(
                        f"\r{Fore.GREEN}Search complete: {Fore.YELLOW}[{'=' * 50}] 100%{Style.RESET_ALL}"
                    )
                else:
                    print("\rSearch complete: [" + "=" * 50 + "] 100%")

            return match_count

        except FileNotFoundError:
            print_styled_message(f"File '{filepath}' not found.", "error")
            return 0
        except PermissionError:
            print_styled_message(
                f"Permission denied when trying to read '{filepath}'.", "error"
            )
            return 0
        except Exception as e:
            print_styled_message(
                f"An error occurred while reading '{filepath}': {e}", "error"
            )
            return 0

    except Exception as e:
        print_styled_message(f"An unexpected error occurred: {e}", "error")
        return 0


def find_next_occurrence(content: str, search_text: str, start_pos: int = 0) -> int:
    """
    Finds the next occurrence of search_text in content starting from start_pos.
    Returns the position of the match or -1 if not found.
    """
    search_func = content.find(search_text, start_pos)
    return search_func


def search_with_context(filepath: Path, search_text: str, chunk_size: int):
    """
    Searches for occurrences of search_text in the file and displays context around each match.
    Uses a chunked reading approach to handle large files without loading them entirely into memory.
    Enhanced with better styling and navigation that utilizes the existing cache mechanism.
    """
    try:
        # Validate inputs
        if not search_text:
            print_styled_message("Search text cannot be empty.", "error")
            return

        if not filepath or not filepath.exists():
            print_styled_message(f"File '{filepath}' does not exist.", "error")
            return

        if not filepath.is_file():
            print_styled_message(f"'{filepath}' is not a file.", "error")
            return

        # Get file size for progress reporting
        try:
            file_size = filepath.stat().st_size
        except (OSError, IOError) as e:
            print_styled_message(f"Could not get file size: {e}", "error")
            return

        if file_size == 0:
            print_styled_message(f"File '{filepath.name}' is empty.", "warning")
            return

        # Display search information
        if RICH_AVAILABLE:
            console.print(
                Panel.fit(
                    Text(f"Searching in: {filepath.name}", style="bold cyan"),
                    border_style="cyan",
                )
            )

            console.print(f"[bold]Search term:[/bold] [yellow]'{search_text}'[/yellow]")
            console.print(
                f"[bold]File size:[/bold] [yellow]{format_file_size(file_size)}[/yellow]"
            )

            with console.status(
                "[bold green]Searching...[/bold green]", spinner="dots"
            ):
                # Search logic would be similar but with rich formatting for output
                pass
        elif COLORAMA_AVAILABLE:
            print(
                f"\n{Fore.BLUE}Searching file '{Fore.CYAN}{filepath.name}{Fore.BLUE}' ({format_file_size(file_size)}) for '{Fore.YELLOW}{search_text}{Fore.BLUE}'...{Style.RESET_ALL}"
            )
        else:
            print(
                f"\nSearching file '{filepath.name}' ({format_file_size(file_size)}) for '{search_text}'..."
            )

        # First, search the entire file to find all occurrences
        occurrences = []
        current_pos = 0

        # Use a larger chunk size for initial searching to balance speed and memory
        search_chunk_size = min(1024 * 1024, file_size // 10)  # 1MB or 1/10 of file
        search_chunk_size = max(1024, search_chunk_size)  # At least 1KB

        # Initialize the file cache for this file if not already present
        if filepath not in chunk_cache:
            chunk_cache[filepath] = deque(maxlen=CHUNK_CACHE_SIZE)

        # Start searching with proper error handling
        try:
            with open(filepath, "rb") as f:
                while current_pos < file_size:
                    try:
                        # Read a chunk and decode
                        f.seek(current_pos)
                        chunk_bytes = f.read(search_chunk_size)
                        if not chunk_bytes:
                            break

                        decoded_chunk = decode_bytes(chunk_bytes)

                        # Find all occurrences in this chunk
                        pos = 0
                        while True:
                            match_pos = find_next_occurrence(
                                decoded_chunk, search_text, pos
                            )
                            if match_pos == -1:
                                break

                            # Record the absolute position in the file
                            abs_match_pos = current_pos + match_pos
                            occurrences.append(abs_match_pos)

                            # Move past this match
                            pos = match_pos + len(search_text)

                        # Cache this chunk if it contains matches
                        if pos > 0:
                            try:
                                add_to_cache(
                                    filepath, current_pos, chunk_bytes, decoded_chunk
                                )
                            except Exception as e:
                                # If caching fails, continue anyway - just won't be cached
                                print_styled_message(
                                    f"Warning: Failed to cache chunk: {e}", "warning"
                                )

                        # Move to next chunk, with overlap to catch matches at chunk boundaries
                        overlap = min(len(search_text) * 2, search_chunk_size // 2)
                        current_pos += search_chunk_size - overlap

                    except UnicodeDecodeError as e:
                        # Handle decode errors by skipping ahead
                        print_styled_message(
                            f"Warning: Unicode decode error at position {current_pos}: {e}",
                            "warning",
                        )
                        current_pos += search_chunk_size // 2  # Skip ahead
                    except Exception as e:
                        # For other errors, log and continue
                        print_styled_message(
                            f"Warning: Error processing chunk at position {current_pos}: {e}",
                            "warning",
                        )
                        current_pos += search_chunk_size // 2  # Skip ahead
        except IOError as e:
            print_styled_message(f"Error opening file: {e}", "error")
            return

        # Report if no occurrences found
        if not occurrences:
            print_styled_message(
                f"No occurrences of '{search_text}' found in '{filepath.name}'.",
                "warning",
            )
            return

        print_styled_message(
            f"Found {len(occurrences)} occurrence(s) of '{search_text}'.", "success"
        )

        # Navigate through the occurrences
        current_index = 0
        continue_search = True

        while continue_search and current_index < len(occurrences):
            # Get the current match position
            match_pos = occurrences[current_index]

            # Calculate the chunk start position for viewing (center match in the chunk)
            chunk_start = max(0, match_pos - chunk_size // 2)

            try:
                # Display the chunk containing the match
                chunk_bytes, decoded_chunk = display_file_chunk(
                    filepath, chunk_start, chunk_size
                )

                if chunk_bytes is None or not decoded_chunk:
                    print_styled_message(
                        f"Error: Could not read file at position {chunk_start}.",
                        "error",
                    )
                    # Try to move to next match
                    current_index += 1
                    continue

                # Calculate relative position of the match within the chunk
                rel_match_start = match_pos - chunk_start

                # If match is not visible in current chunk (rare edge case), adjust and try again
                if rel_match_start < 0 or rel_match_start >= len(decoded_chunk):
                    # This should be rare - direct read at match position
                    chunk_start = max(0, match_pos - len(search_text))
                    chunk_bytes, decoded_chunk = display_file_chunk(
                        filepath, chunk_start, chunk_size
                    )
                    rel_match_start = match_pos - chunk_start

                    # If still invalid, skip this match
                    if (
                        chunk_bytes is None
                        or not decoded_chunk
                        or rel_match_start < 0
                        or rel_match_start >= len(decoded_chunk)
                    ):
                        print_styled_message(
                            f"Error: Could not locate match at position {match_pos}.",
                            "error",
                        )
                        current_index += 1
                        continue

                # Highlight the match
                if RICH_AVAILABLE:
                    console.print(
                        Panel(
                            Text(
                                f"Occurrence #{current_index + 1}/{len(occurrences)} at position {match_pos}",
                                style="bold yellow",
                            ),
                            border_style="yellow",
                        )
                    )

                    # Get the context around match for highlighting
                    rel_match_end = min(
                        rel_match_start + len(search_text), len(decoded_chunk)
                    )

                    # Create a text object with highlighting just for the match
                    context_text = Text()
                    context_text.append(decoded_chunk[:rel_match_start])
                    context_text.append(
                        decoded_chunk[rel_match_start:rel_match_end], style="bold red"
                    )
                    context_text.append(decoded_chunk[rel_match_end:])

                    # Wrap in a panel for better visibility
                    console.print(Panel(context_text, border_style="blue"))

                    # Navigation options similar to main viewer
                    nav_grid = Table.grid(padding=(1, 6))
                    nav_grid.add_column()
                    nav_grid.add_column()
                    nav_grid.add_column()

                    # Row 1: Navigation options
                    row1 = []
                    if current_index > 0:
                        row1.append("[bold cyan][←][/bold cyan] Previous match")
                    else:
                        row1.append(" " * 10)  # Empty space for alignment

                    if current_index < len(occurrences) - 1:
                        row1.append("[bold cyan][→][/bold cyan] Next match")
                    else:
                        row1.append("[bold yellow][→][/bold yellow] End of matches")

                    row1.append("[bold green][C][/bold green] Change size")

                    # Row 2: Restart, back, and quit
                    row2 = [
                        "[bold yellow][R][/bold yellow] Restart",
                        "[bold magenta][B][/bold magenta] Back to list",
                        "[bold red][Q][/bold red] Quit search",
                    ]

                    nav_grid.add_row(*row1)
                    nav_grid.add_row(*row2)

                    # Create panel for navigation controls
                    navigation_panel = Panel(
                        nav_grid,
                        title="Navigation Controls",
                        border_style="blue",
                        padding=(1, 2),
                    )

                    console.print(navigation_panel)
                else:
                    # Use the existing print_highlighted_json_chunk function but with our own highlighting
                    # First, create a modified version of the decoded chunk with markers around the match
                    # These markers will be used for styling in terminal output

                    # Print occurrence info
                    print(
                        f"\n--- Occurrence #{current_index + 1}/{len(occurrences)} at position {match_pos} ---"
                    )

                    # For Colorama and basic output, just print with basic highlighting
                    if COLORAMA_AVAILABLE:
                        # Calculate the match boundaries
                        rel_match_end = min(
                            rel_match_start + len(search_text), len(decoded_chunk)
                        )

                        # Split into pre-match, match, and post-match
                        pre_match = decoded_chunk[:rel_match_start]
                        match_text = decoded_chunk[rel_match_start:rel_match_end]
                        post_match = decoded_chunk[rel_match_end:]

                        # Print with highlighting
                        print(pre_match, end="")
                        print(
                            f"{Fore.RED}{Style.BRIGHT}{match_text}{Style.RESET_ALL}",
                            end="",
                        )
                        print(post_match)

                        # Navigation options in a container
                        print(
                            f"\n{Fore.BLUE}╔══════════════════ Navigation Controls ══════════════════╗{Style.RESET_ALL}"
                        )

                        # Row 1
                        row1_parts = []
                        if current_index > 0:
                            row1_parts.append(
                                f"{Fore.CYAN}[←]{Style.RESET_ALL} Previous match"
                            )
                        else:
                            row1_parts.append(" " * 10)  # Empty space for alignment

                        if current_index < len(occurrences) - 1:
                            row1_parts.append(
                                f"{Fore.CYAN}[→]{Style.RESET_ALL} Next match"
                            )
                        else:
                            row1_parts.append(
                                f"{Fore.YELLOW}[→]{Style.RESET_ALL} End of matches"
                            )

                        row1_parts.append(
                            f"{Fore.GREEN}[C]{Style.RESET_ALL} Change size"
                        )

                        # Row 2
                        row2_parts = [
                            f"{Fore.YELLOW}[R]{Style.RESET_ALL} Restart",
                            f"{Fore.MAGENTA}[B]{Style.RESET_ALL} Back to list",
                            f"{Fore.RED}[Q]{Style.RESET_ALL} Quit search",
                        ]

                        print(
                            f"{Fore.BLUE}║{Style.RESET_ALL}  "
                            + "    ".join(row1_parts)
                            + f"  {Fore.BLUE}║{Style.RESET_ALL}"
                        )
                        print(
                            f"{Fore.BLUE}║{Style.RESET_ALL}  "
                            + "    ".join(row2_parts)
                            + f"  {Fore.BLUE}║{Style.RESET_ALL}"
                        )
                        print(
                            f"{Fore.BLUE}╚════════════════════════════════════════════════════════╝{Style.RESET_ALL}"
                        )
                    else:
                        # Basic terminal output
                        # Calculate the match boundaries
                        rel_match_end = min(
                            rel_match_start + len(search_text), len(decoded_chunk)
                        )

                        if PYGMENTS_AVAILABLE:
                            try:
                                # Split into pre-match, match, and post-match
                                pre_match = decoded_chunk[:rel_match_start]
                                match_text = decoded_chunk[
                                    rel_match_start:rel_match_end
                                ]
                                post_match = decoded_chunk[rel_match_end:]

                                print(pre_match, end="")
                                # Use a different color for the match
                                sys.stdout.write("\033[91m" + match_text + "\033[0m")
                                print(post_match)
                            except Exception as e:
                                print(f"(Highlighting error: {e})")
                                print(decoded_chunk)
                        else:
                            print(decoded_chunk)

                        # Navigation options in a container
                        print(
                            "\n+------------------ Navigation Controls ------------------+"
                        )

                        # Row 1
                        row1_parts = []
                        if current_index > 0:
                            row1_parts.append("[←] Previous match")
                        else:
                            row1_parts.append(" " * 10)  # Empty space for alignment

                        if current_index < len(occurrences) - 1:
                            row1_parts.append("[→] Next match")
                        else:
                            row1_parts.append("[→] End of matches")

                        row1_parts.append("[C] Change size")

                        # Row 2
                        row2_parts = [
                            "[R] Restart",
                            "[B] Back to list",
                            "[Q] Quit search",
                        ]

                        print("|  " + "    ".join(row1_parts) + "  |")
                        print("|  " + "    ".join(row2_parts) + "  |")
                        print(
                            "+--------------------------------------------------------+"
                        )

                # Get navigation choice
                try:
                    while True:
                        key = get_key()
                        if key == "right" and current_index < len(occurrences) - 1:
                            current_index += 1
                            break
                        elif key == "left" and current_index > 0:
                            current_index -= 1
                            break
                        elif key == "q" or key == "Q":
                            continue_search = False
                            return
                        elif key == "c" or key == "C":  # Change chunk size
                            try:
                                new_size = change_chunk_size(chunk_size)
                                if new_size != chunk_size:
                                    chunk_size = new_size
                                    print_styled_message(
                                        f"Chunk size set to {format_file_size(chunk_size)}.",
                                        "success",
                                    )
                            except Exception as e:
                                print_styled_message(
                                    f"Error changing chunk size: {e}", "error"
                                )
                            # Reshow the current match with new chunk size
                            break
                        elif key == "r" or key == "R":  # Restart search
                            return search_with_context(
                                filepath, search_text, chunk_size
                            )
                        elif key == "b" or key == "B":  # Back to file list
                            return
                        elif key not in [
                            "right",
                            "left",
                            "q",
                            "Q",
                            "c",
                            "C",
                            "r",
                            "R",
                            "b",
                            "B",
                        ]:
                            print_styled_message(
                                "Press [←]/[→] to navigate, [C] to change size, [R] to restart, [B] for file list, or [Q] to quit",
                                "info",
                            )
                except Exception as e:
                    print_styled_message(f"Error handling key input: {e}", "error")
                    # If key handling fails, try to continue to next match
                    current_index += 1

            except Exception as e:
                print_styled_message(
                    f"Error displaying match #{current_index + 1}: {e}", "error"
                )
                # Skip to next match
                current_index += 1

        if continue_search and len(occurrences) > 0:
            print_styled_message("Reached the end of search results.", "info")

    except FileNotFoundError:
        print_styled_message(f"File '{filepath}' not found.", "error")
    except PermissionError:
        print_styled_message(
            f"Permission denied when trying to read '{filepath}'.", "error"
        )
    except MemoryError:
        print_styled_message(
            f"Not enough memory to process '{filepath}'. Try using smaller chunk sizes.",
            "error",
        )
    except Exception as e:
        print_styled_message(
            f"An error occurred while searching '{filepath}': {e}", "error"
        )


def get_from_cache(
    filepath: Path, offset: int
) -> Tuple[Optional[bytes], Optional[str]]:
    """
    Tries to retrieve a chunk from cache based on filepath and offset.
    Returns (None, None) if not found in cache.
    """
    if filepath not in chunk_cache:
        return None, None

    for cached_offset, raw_bytes, decoded_string in chunk_cache[filepath]:
        if cached_offset == offset:
            return raw_bytes, decoded_string

    return None, None


def add_to_cache(filepath: Path, offset: int, raw_bytes: bytes, decoded_string: str):
    """
    Adds a chunk to the cache, maintaining the cache size limit.
    """
    if filepath not in chunk_cache:
        chunk_cache[filepath] = deque(maxlen=CHUNK_CACHE_SIZE)

    # Check if this offset is already in cache and store the exact item to remove
    item_to_remove = None
    for cached_offset, cached_bytes, cached_string in chunk_cache[filepath]:
        if cached_offset == offset:
            item_to_remove = (cached_offset, cached_bytes, cached_string)
            break

    # Remove the item if found
    if item_to_remove is not None:
        try:
            chunk_cache[filepath].remove(item_to_remove)
        except ValueError:
            # If for some reason the item can't be removed (shouldn't happen), just continue
            pass

    # Add the new chunk to the cache
    chunk_cache[filepath].append((offset, raw_bytes, decoded_string))


def display_file_chunk(
    filepath: Path, offset: int, chunk_size: int
) -> Tuple[Optional[bytes], Optional[str]]:
    """
    Reads a chunk of a file from a given offset, decodes it, and prepares it for display.
    Returns the raw bytes read and the decoded string, or (None, None) on EOF or error.
    First checks cache before reading from disk.
    """
    # Try to get from cache first
    cached_bytes, cached_string = get_from_cache(filepath, offset)
    if cached_bytes is not None:
        return cached_bytes, cached_string

    # Not in cache, read from disk
    try:
        with open(filepath, "rb") as f:
            f.seek(offset)
            chunk_bytes = f.read(chunk_size)
            if not chunk_bytes:
                return None, None  # End of file

            decoded_string = decode_bytes(chunk_bytes)

            # Add to cache
            try:
                add_to_cache(filepath, offset, chunk_bytes, decoded_string)
            except (MemoryError, ValueError) as e:
                # If caching fails, continue anyway - just won't be cached
                print(f"\nWarning: Failed to cache chunk: {e}")

            return chunk_bytes, decoded_string
    except (FileNotFoundError, PermissionError, IOError) as e:
        print(f"\nError: {e}")
        return None, None


def print_highlighted_json_chunk(
    decoded_string: str, filepath: Path, offset: int, bytes_len: int
):
    """Prints the decoded string with enhanced styling."""
    # Get file size for percentage calculation
    try:
        file_size = filepath.stat().st_size
        position_percent = offset * 100 // file_size if file_size > 0 else 0
    except (OSError, IOError, AttributeError):  # Handle file access and stat errors
        # If we can't get the file size, just use 0 for percentage
        position_percent = 0
        file_size = 0

    # Get terminal width for proper formatting
    term_width = (
        shutil.get_terminal_size().columns
        if hasattr(shutil, "get_terminal_size")
        else 80
    )

    if RICH_AVAILABLE:
        file_info = Text()
        file_info.append("File: ", style="dim")
        file_info.append(filepath.name, style="cyan bold")
        file_info.append("\nBytes: ", style="dim")
        file_info.append(f"{offset} - {offset + bytes_len - 1}", style="yellow")
        file_info.append(
            f" ({position_percent}% through file, {bytes_len} bytes)", style="dim"
        )

        console.print(Panel(file_info, border_style="blue"))

        # For Rich, use Pygments with monokai style instead of Rich's built-in JSON detection
        try:
            # Try to find JSON content for highlighting
            json_starters = ["{", "["]
            json_start_index = -1
            for i, char in enumerate(decoded_string):
                if char in json_starters:
                    json_start_index = i
                    break

            if json_start_index != -1:
                # Split content into pre-JSON and potential JSON portions
                pre_json_part = decoded_string[:json_start_index]
                potential_json_part = decoded_string[json_start_index:]

                # Print the non-JSON portion as plain text
                if pre_json_part:
                    console.print(pre_json_part, end="")

                # Use Pygments with monokai style for the JSON part
                if PYGMENTS_AVAILABLE:
                    try:
                        formatter = Terminal256Formatter(style="monokai")
                        highlighted = highlight(
                            potential_json_part, JsonLexer(), formatter
                        )
                        # Print raw highlighted content without Rich's processing
                        print(highlighted, end="")
                    except Exception:
                        # Fall back to Rich's default rendering if highlighting fails
                        console.print(
                            potential_json_part, overflow="fold", width=term_width
                        )
                else:
                    # No Pygments, use Rich's default rendering
                    console.print(
                        potential_json_part, overflow="fold", width=term_width
                    )
            else:
                # No JSON found, use Rich's default rendering
                console.print(decoded_string, overflow="fold", width=term_width)
        except Exception as e:
            console.print(f"[yellow](Styling error: {e})[/yellow]")
            console.print(decoded_string, overflow="fold", width=term_width)

    elif COLORAMA_AVAILABLE:
        # Use colorama if available for the header
        if COLORAMA_AVAILABLE:
            header = f"\n{Fore.BLUE}--- Displaying bytes {offset} - {offset + bytes_len -1} of '{filepath.name}' ({position_percent}% through file, {bytes_len} bytes) ---{Style.RESET_ALL}"
        else:
            header = f"\n--- Displaying bytes {offset} - {offset + bytes_len -1} of '{filepath.name}' ({position_percent}% through file, {bytes_len} bytes) ---"

        print(header)

        try:
            # First, try to parse the string as JSON to pretty print it
            try:
                import json

                # Try to find JSON in the string
                json_starters = ["{", "["]
                json_start_index = -1
                for i, char in enumerate(decoded_string):
                    if char in json_starters:
                        json_start_index = i
                        break

                if json_start_index != -1:
                    # Extract potential JSON
                    potential_json = decoded_string[json_start_index:]
                    pre_json = decoded_string[:json_start_index]

                    try:
                        # Try to parse and pretty-print the JSON
                        parsed_json = json.loads(potential_json)
                        # Use a smaller indent to fit more content horizontally
                        json_str = json.dumps(parsed_json, indent=2)

                        # Print any content before the JSON
                        if pre_json:
                            print(pre_json, end="")

                        # Split into lines and print with highlighting while respecting terminal width
                        json_lines = json_str.split("\n")
                        for line in json_lines:
                            # Skip lines that are too long
                            if len(line) > term_width:
                                # Split long lines
                                for i in range(0, len(line), term_width):
                                    sub_line = line[i : i + term_width]
                                    if PYGMENTS_AVAILABLE:
                                        formatter = Terminal256Formatter(style="autumn")
                                        highlighted = highlight(
                                            sub_line, JsonLexer(), formatter
                                        )
                                        print(highlighted, end="")
                                    else:
                                        print(sub_line, end="")
                                    # Only add newline if this isn't the last segment
                                    if i + term_width < len(line):
                                        print("")
                            else:
                                # Line fits within terminal width
                                if PYGMENTS_AVAILABLE:
                                    formatter = Terminal256Formatter(style="autumn")
                                    highlighted = highlight(
                                        line, JsonLexer(), formatter
                                    )
                                    print(highlighted)
                                else:
                                    print(line)
                        success = True
                    except Exception:
                        # If JSON parsing fails, fall back to normal printing
                        success = False
                else:
                    # No JSON found, use normal printing
                    success = False

                if not success:
                    # Handle normal (non-JSON) printing or JSON parsing failure
                    lines = decoded_string.splitlines()
                    for line in lines:
                        if len(line) > term_width:
                            # Split this line to fit terminal width
                            for i in range(0, len(line), term_width):
                                print(line[i : i + term_width])
                        else:
                            print(line)

            except ImportError:
                # If json module not available, fall back to simple printing
                lines = decoded_string.splitlines()
                for line in lines:
                    if len(line) > term_width:
                        # Split this line to fit terminal width
                        for i in range(0, len(line), term_width):
                            print(line[i : i + term_width])
                    else:
                        print(line)

        except Exception as e:
            # If any high-level error occurs, print as plain text with basic line wrapping
            print(f"(Display error: {e})")
            lines = decoded_string.splitlines()
            for line in lines:
                if len(line) > term_width:
                    for i in range(0, len(line), term_width):
                        print(line[i : i + term_width])
                else:
                    print(line)

        # Restore end of chunk footer
        if COLORAMA_AVAILABLE:
            print(
                f"\n{Fore.BLUE}--- End of chunk ({filepath.name}) ---{Style.RESET_ALL}"
            )
        else:
            print(f"\n--- End of chunk ({filepath.name}) ---")
    else:
        # No syntax highlighting available
        header = f"\n--- Displaying bytes {offset} - {offset + bytes_len -1} of '{filepath.name}' ({position_percent}% through file, {bytes_len} bytes) ---"
        print(header)

        # Simple line-by-line printing with width management
        lines = decoded_string.splitlines()
        for line in lines:
            if len(line) > term_width:
                # Split this line to fit terminal width
                for i in range(0, len(line), term_width):
                    print(line[i : i + term_width])
            else:
                print(line)

        # Restore end of chunk footer
        print(f"\n--- End of chunk ({filepath.name}) ---")


def print_navigation_help(
    filepath: Path,
    current_offset: int,
    current_chunk_size: int,
    offsets_history: List[int],
    current_history_pos: int,
):
    """Prints navigation options with enhanced styling."""
    if RICH_AVAILABLE:
        # Create a navigation panel with controls
        nav_grid = Table.grid(padding=(1, 6))
        nav_grid.add_column()
        nav_grid.add_column()
        nav_grid.add_column()

        # Row 1: Arrow navigation and change size
        row1 = []
        if current_offset > 0:
            row1.append("[bold cyan][←][/bold cyan] Previous chunk")
        else:
            row1.append(" " * 10)  # Empty space for alignment

        row1.append("[bold cyan][→][/bold cyan] Next chunk")
        row1.append("[bold green][C][/bold green] Change size")

        # Row 2: Restart, back, and quit
        row2 = [
            "[bold yellow][R][/bold yellow] Restart",
            "[bold magenta][B][/bold magenta] Back to list",
            "[bold red][Q][/bold red] Quit",
        ]

        nav_grid.add_row(*row1)
        nav_grid.add_row(*row2)

        # Create panel for navigation controls
        navigation_panel = Panel(
            Group(
                nav_grid,
                Text(
                    f"Current chunk size: {format_file_size(current_chunk_size)}",
                    style="yellow",
                ),
            ),
            title="Navigation Controls",
            border_style="blue",
            padding=(1, 2),
        )

        console.print(navigation_panel)

    elif COLORAMA_AVAILABLE:
        print(
            f"\n{Fore.BLUE}╔══════════════════ Navigation Controls ══════════════════╗{Style.RESET_ALL}"
        )

        # Row 1: Arrow navigation and change size
        row1_parts = []
        if current_offset > 0:
            row1_parts.append(f"{Fore.CYAN}[←]{Style.RESET_ALL} Previous chunk")
        else:
            row1_parts.append(" " * 10)  # Empty space for alignment

        row1_parts.append(f"{Fore.CYAN}[→]{Style.RESET_ALL} Next chunk")
        row1_parts.append(f"{Fore.GREEN}[C]{Style.RESET_ALL} Change size")

        # Row 2: Restart, back, and quit
        row2_parts = [
            f"{Fore.YELLOW}[R]{Style.RESET_ALL} Restart",
            f"{Fore.MAGENTA}[B]{Style.RESET_ALL} Back to list",
            f"{Fore.RED}[Q]{Style.RESET_ALL} Quit",
        ]

        print(
            f"{Fore.BLUE}║{Style.RESET_ALL}  "
            + "    ".join(row1_parts)
            + f"  {Fore.BLUE}║{Style.RESET_ALL}"
        )
        print(
            f"{Fore.BLUE}║{Style.RESET_ALL}  "
            + "    ".join(row2_parts)
            + f"  {Fore.BLUE}║{Style.RESET_ALL}"
        )

        # Current chunk size info
        print(
            f"{Fore.BLUE}║{Style.RESET_ALL} Current chunk size: {Fore.YELLOW}{format_file_size(current_chunk_size)}{Style.RESET_ALL} {Fore.BLUE}║{Style.RESET_ALL}"
        )
        print(
            f"{Fore.BLUE}╚════════════════════════════════════════════════════════╝{Style.RESET_ALL}"
        )

        # Clear the line and print without newline
        sys.stdout.write(f"\r{Fore.BLUE}Key: {Style.RESET_ALL}")
        sys.stdout.flush()
    else:
        print("\n+------------------ Navigation Controls ------------------+")

        # Row 1: Arrow navigation and change size
        row1_parts = []
        if current_offset > 0:
            row1_parts.append("[←] Previous chunk")
        else:
            row1_parts.append(" " * 10)  # Empty space for alignment

        row1_parts.append("[→] Next chunk")
        row1_parts.append("[C] Change size")

        # Row 2: Restart, back, and quit
        row2_parts = ["[R] Restart", "[B] Back to list", "[Q] Quit"]

        print("|  " + "    ".join(row1_parts) + "  |")
        print("|  " + "    ".join(row2_parts) + "  |")

        # Current chunk size info
        print(f"| Current chunk size: {format_file_size(current_chunk_size)} |")
        print("+--------------------------------------------------------+")

        # Clear the line and print without newline
        sys.stdout.write("\rKey: ")
        sys.stdout.flush()


def view_file_interactively(filepath: Path, initial_chunk_size: int):
    """
    Allows interactive viewing of a file, chunk by chunk, with arrow key navigation.
    Enhanced with better styling.
    """
    current_offset = 0
    current_chunk_size = initial_chunk_size
    offsets_history = [0]  # Track offset history for navigation
    current_history_pos = 0

    if RICH_AVAILABLE:
        console.print(
            Panel.fit(
                Text(f"Viewing: {filepath.name}", style="bold cyan"),
                border_style="cyan",
            )
        )
    elif COLORAMA_AVAILABLE:
        print(
            f"\n{Fore.CYAN}Viewing file: {Style.BRIGHT}{filepath.name}{Style.RESET_ALL}\n"
        )
    else:
        print(f"\nViewing file: {filepath.name}\n")

    while True:
        raw_bytes, decoded_chunk = display_file_chunk(
            filepath, current_offset, current_chunk_size
        )

        if raw_bytes is None:  # Error occurred or EOF on first read
            if current_offset == 0:  # Error on first read
                print_styled_message(
                    f"Could not read initial chunk of '{filepath.name}'.", "error"
                )
            else:  # EOF reached
                print_styled_message(f"End of file '{filepath.name}' reached.", "info")
            break

        actual_bytes_read = len(raw_bytes)
        print_highlighted_json_chunk(
            decoded_chunk, filepath, current_offset, actual_bytes_read
        )

        # Check if we reached EOF
        eof_reached = actual_bytes_read < current_chunk_size

        if eof_reached:
            print_styled_message(f"End of file '{filepath.name}' reached.", "info")
            if RICH_AVAILABLE:
                console.print(
                    "[cyan]Press 'b' to go back to file list, 'q' to quit, or ← to view previous chunk[/cyan]"
                )
            elif COLORAMA_AVAILABLE:
                print(
                    f"{Fore.CYAN}Press 'b' to go back to file list, 'q' to quit, or ← to view previous chunk{Style.RESET_ALL}"
                )
            else:
                print(
                    "Press 'b' to go back to file list, 'q' to quit, or ← to view previous chunk"
                )

        print_navigation_help(
            filepath,
            current_offset,
            current_chunk_size,
            offsets_history,
            current_history_pos,
        )

        # Get key without requiring Enter
        key = get_key()

        if key == "right" and not eof_reached:  # Right arrow key for next chunk
            # Save current position before moving
            if current_history_pos < len(offsets_history) - 1:
                # If we've gone back and now go forward again, trim the future history
                offsets_history = offsets_history[: current_history_pos + 1]

            current_offset += actual_bytes_read
            offsets_history.append(current_offset)
            current_history_pos = len(offsets_history) - 1
        elif key == "left" and current_offset > 0:  # Left arrow key for previous chunk
            if current_history_pos > 0:
                current_history_pos -= 1
                current_offset = offsets_history[current_history_pos]
            else:
                # Already at earliest recorded position, go to start
                current_offset = 0
        elif key == "c" or key == "C":  # Change chunk size
            if RICH_AVAILABLE:
                console.print(
                    Panel(
                        Text("Change Chunk Size", style="bold cyan"),
                        border_style="cyan",
                    )
                )
                new_size = change_chunk_size(current_chunk_size)
                if new_size != current_chunk_size:
                    current_chunk_size = new_size
            else:
                print("\nEnter new chunk size in bytes (e.g., 1024, 2k, 1m):")
                while True:
                    try:
                        new_size_str = (
                            input(
                                f"New size (min {MIN_CHUNK_SIZE_BYTES}, max {MAX_CHUNK_SIZE_BYTES}): "
                            )
                            .strip()
                            .lower()
                        )
                        if not new_size_str:
                            print_styled_message("Chunk size not changed.", "info")
                            break

                        multiplier = 1
                        if new_size_str.endswith("k"):
                            multiplier = 1024
                            new_size_str = new_size_str[:-1]
                        elif new_size_str.endswith("m"):
                            multiplier = 1024 * 1024
                            new_size_str = new_size_str[:-1]

                        new_size = int(new_size_str) * multiplier

                        if MIN_CHUNK_SIZE_BYTES <= new_size <= MAX_CHUNK_SIZE_BYTES:
                            current_chunk_size = new_size
                            print_styled_message(
                                f"Chunk size set to {format_file_size(current_chunk_size)} bytes.",
                                "success",
                            )
                            # Stay at current offset but with new chunk size
                            break
                        else:
                            print_styled_message(
                                f"Invalid size. Must be between {format_file_size(MIN_CHUNK_SIZE_BYTES)} and {format_file_size(MAX_CHUNK_SIZE_BYTES)}.",
                                "error",
                            )
                    except ValueError:
                        print_styled_message(
                            "Invalid input. Please enter a number (optionally with k/m suffix).",
                            "error",
                        )
        elif key == "r" or key == "R":  # Restart from beginning
            current_offset = 0
            offsets_history = [0]
            current_history_pos = 0
            print_styled_message(f"Restarting view for '{filepath.name}'.", "info")
        elif key == "b" or key == "B":  # Back to file list
            return "back"
        elif key == "q" or key == "Q":  # Quit
            return "quit"
        else:
            # Ignore other keys
            pass


def main():
    """Main function to drive the JSON visualizer."""
    # Clear the screen for a clean start
    os.system("cls" if os.name == "nt" else "clear")

    # Display beautiful header
    if PYFIGLET_AVAILABLE:
        header = pyfiglet.figlet_format("MRF Explorer", font="slant")
        if COLORAMA_AVAILABLE:
            print(Fore.CYAN + Style.BRIGHT + header + Style.RESET_ALL)
        else:
            print(header)
    else:
        if COLORAMA_AVAILABLE:
            print(
                Fore.CYAN + Style.BRIGHT + "\n=== MRF EXPLORER ===\n" + Style.RESET_ALL
            )
        else:
            print("\n=== MRF EXPLORER ===\n")

    # Show welcome message with rich formatting if available
    if RICH_AVAILABLE:
        # Create a container to hold all welcome elements
        welcome_content = []

        # Welcome message
        welcome_text = Text("Explore and visualize JSON files with ease!\n")
        welcome_text.append(
            "Navigate through large files chunk by chunk and search for content."
        )
        welcome_content.append(welcome_text)
        welcome_content.append("")  # Add spacing

        # Create a feature table
        feature_table = Table(
            show_header=True, header_style="bold magenta", box=box.ROUNDED
        )
        feature_table.add_column("Feature")
        feature_table.add_column("Description")

        feature_table.add_row("📁 Tab completion", "Easy directory navigation with tab")
        feature_table.add_row("🎨 Syntax highlighting", "Beautiful JSON visualization")
        feature_table.add_row(
            "⬅️ ➡️ Arrow navigation", "Navigate through files chunk by chunk"
        )
        feature_table.add_row("🔍 Search functionality", "Find content within files")
        feature_table.add_row("⚙️ Adjustable chunks", "Change view size on the fly")

        welcome_content.append(feature_table)
        welcome_content.append("")  # Add spacing

        # Add folder selection instructions
        folder_instructions = Text()
        folder_instructions.append(
            "You'll be prompted to enter the path to a folder containing JSON files.\n",
            style="green",
        )
        folder_instructions.append(
            "Use Tab for path completion. You can use ~ to expand to your home directory.",
            style="green",
        )
        welcome_content.append(folder_instructions)
        welcome_content.append("")  # Add spacing

        # Library status panel
        libs = [
            ("Pygments", PYGMENTS_AVAILABLE),
            ("Colorama", COLORAMA_AVAILABLE),
            ("Rich", RICH_AVAILABLE),
            ("Pyfiglet", PYFIGLET_AVAILABLE),
        ]

        # Only show status if any libraries are missing
        missing_libs = [lib for lib, available in libs if not available]
        if missing_libs:
            status_table = Table(show_header=False, box=box.SIMPLE)
            status_table.add_column("Missing Libraries", style="red")
            status_table.add_column("Install Command", style="dim")

            status_table.title = "Missing Libraries"
            status_table.title_style = "red"
            status_table.border_style = "red"

            for lib, available in libs:
                if not available:
                    status_table.add_row(f"✗ {lib}", f"pip install {lib.lower()}")

            welcome_content.append(status_table)
            welcome_content.append("")  # Add spacing

            if not all([PYGMENTS_AVAILABLE, COLORAMA_AVAILABLE, RICH_AVAILABLE]):
                welcome_content.append(
                    Text("Tip: Install all missing libraries at once:", style="yellow")
                )
                welcome_content.append(
                    Text(
                        "pip install pygments colorama rich pyfiglet termcolor",
                        style="dim",
                    )
                )

        # Place all welcome content in a single panel
        console.print(
            Panel(
                Group(*welcome_content),
                title="Welcome to the MRF Explorer",
                title_align="center",
                border_style="cyan",
                padding=(1, 2),
                width=90,
            )
        )
    else:
        print(
            "Make a folder on your computer with your JSON files in it to get started."
        )
        print("You can use the tilde (~) to expand to your home directory.")
        print("\nFeatures:")
        if COLORAMA_AVAILABLE:
            print(Fore.GREEN + "- Tab completion for folder paths" + Style.RESET_ALL)
            print(
                Fore.GREEN
                + "- JSON syntax highlighting (if Pygments is installed)"
                + Style.RESET_ALL
            )
            print(
                Fore.GREEN
                + "- Navigate through files with the arrow keys"
                + Style.RESET_ALL
            )
            print(Fore.GREEN + "- Change chunk size on the fly" + Style.RESET_ALL)
            print(Fore.GREEN + "- Search for text within files" + Style.RESET_ALL)
            print(Fore.GREEN + "- Go back to file list at any time" + Style.RESET_ALL)
            print(Fore.GREEN + "- Quit the application at any time" + Style.RESET_ALL)
        else:
            print("- Tab completion for folder paths")
            print("- JSON syntax highlighting (if Pygments is installed)")
            print("- Navigate through files with the arrow keys")
            print("- Change chunk size on the fly")
            print("- Search for text within files")
            print("- Go back to file list at any time")
            print("- Quit the application at any time")

        # Library status
        if not PYGMENTS_AVAILABLE:
            print(
                "\n(Pygments library not found. Syntax highlighting will be disabled.)"
            )
            print("(Install with: pip install Pygments)")
        if not COLORAMA_AVAILABLE:
            print("\n(Colorama library not found. Color formatting will be disabled.)")
            print("(Install with: pip install colorama)")

    # print("\n" + "=" * 50 + "\n")

    folder_path = get_folder_path_from_user()
    if not folder_path:
        print_styled_message("No valid folder selected. Exiting.", style="error")
        return

    active_chunk_size = DEFAULT_CHUNK_SIZE_BYTES

    while True:  # Main loop for file selection
        json_files = find_json_files(folder_path)

        if not json_files:
            print_styled_message(
                f"No .json files found in '{folder_path}'.", style="warning"
            )
            retry_folder = (
                input("Would you like to try a different folder? (y/n): ")
                .strip()
                .lower()
            )
            if retry_folder == "y":
                folder_path = get_folder_path_from_user()
                if not folder_path:
                    print_styled_message(
                        "No valid folder selected. Exiting.", style="error"
                    )
                    break
                continue
            else:
                print_styled_message(
                    "Exiting program. Thank you for using MRF Explorer!", style="info"
                )
                break

        # Display files with nice formatting
        display_file_list(json_files, folder_path, active_chunk_size)

        while True:  # Loop for user choice on file list
            try:
                if COLORAMA_AVAILABLE:
                    choice_str = (
                        input(
                            Fore.CYAN
                            + "Select a file number to view, or an option: "
                            + Style.RESET_ALL
                        )
                        .strip()
                        .lower()
                    )
                else:
                    choice_str = (
                        input("Select a file number to view, or an option: ")
                        .strip()
                        .lower()
                    )

                if choice_str == "q" or choice_str == "Q":
                    print_styled_message(
                        "Exiting program. Thank you for using MRF Explorer!",
                        style="info",
                    )
                    return
                elif choice_str == "s" or choice_str == "S":
                    print_styled_message(
                        f"Rescanning folder '{folder_path}'...", style="info"
                    )
                    break  # break inner to rescan
                elif choice_str == "c" or choice_str == "C":
                    active_chunk_size = change_chunk_size(active_chunk_size)
                    break  # break inner to redisplay file list with new chunk info
                elif choice_str == "f" or choice_str == "F":  # Full file search
                    perform_full_file_search(json_files)
                    break  # Break to redisplay file list
                elif (
                    choice_str == "o" or choice_str == "O"
                ):  # Occurrence search with context
                    perform_occurrence_search(json_files, active_chunk_size)
                    break  # Break to redisplay file list
                else:
                    try:
                        file_idx = int(choice_str) - 1
                        if 0 <= file_idx < len(json_files):
                            selected_file = json_files[file_idx]
                            action = view_file_interactively(
                                selected_file, active_chunk_size
                            )
                            if action == "quit":
                                print_styled_message(
                                    "Exiting program. Thank you for using MRF Explorer!",
                                    style="info",
                                )
                                return
                            # If 'back', it will just loop to show file list again
                            break  # break inner to redisplay file list
                        else:
                            print_styled_message(
                                "Invalid file number. Please try again.", style="error"
                            )
                    except ValueError:
                        print_styled_message(
                            "Invalid input. Please enter a number for a file or a letter for an option.",
                            style="error",
                        )
            except ValueError:
                print_styled_message(
                    "Invalid input. Please enter a number for a file or a letter for an option.",
                    style="error",
                )
            except Exception as e:
                print_styled_message(
                    f"An unexpected error occurred: {e}", style="error"
                )


def print_styled_message(message, style="info"):
    """Print a styled message based on the style parameter."""
    if RICH_AVAILABLE:
        if style == "error":
            console.print(f"[bold red]Error:[/bold red] {message}")
        elif style == "warning":
            console.print(f"[bold yellow]Warning:[/bold yellow] {message}")
        elif style == "success":
            console.print(f"[bold green]Success:[/bold green] {message}")
        elif style == "info":
            console.print(f"[bold blue]Info:[/bold blue] {message}")
        else:
            console.print(message)
    elif COLORAMA_AVAILABLE:
        if style == "error":
            print(
                Fore.RED
                + Style.BRIGHT
                + "Error: "
                + Style.NORMAL
                + message
                + Style.RESET_ALL
            )
        elif style == "warning":
            print(
                Fore.YELLOW
                + Style.BRIGHT
                + "Warning: "
                + Style.NORMAL
                + message
                + Style.RESET_ALL
            )
        elif style == "success":
            print(
                Fore.GREEN
                + Style.BRIGHT
                + "Success: "
                + Style.NORMAL
                + message
                + Style.RESET_ALL
            )
        elif style == "info":
            print(
                Fore.BLUE
                + Style.BRIGHT
                + "Info: "
                + Style.NORMAL
                + message
                + Style.RESET_ALL
            )
        else:
            print(message)
    else:
        prefix = ""
        if style == "error":
            prefix = "Error: "
        elif style == "warning":
            prefix = "Warning: "
        elif style == "success":
            prefix = "Success: "
        elif style == "info":
            prefix = "Info: "
        print(prefix + message)


def display_file_list(json_files, folder_path, active_chunk_size):
    """Display the list of JSON files with enhanced formatting."""
    if RICH_AVAILABLE:
        # Create a table for files
        files_table = Table(
            show_header=True, header_style="bold magenta", box=box.ROUNDED
        )
        files_table.add_column("#", style="dim", width=4)
        files_table.add_column("File Name", style="white")
        files_table.add_column("Size", justify="right")
        files_table.add_column("Last Modified")

        for i, f_path in enumerate(json_files):
            file_stat = f_path.stat()
            size = format_file_size(file_stat.st_size)
            mod_time = format_time(file_stat.st_mtime)

            files_table.add_row(str(i + 1), f_path.name, size, mod_time)

        console.print(
            Panel.fit(
                Text(f"MRF files in {folder_path}", style="bold green"),
                border_style="cyan",
                padding=(0, 1),
            )
        )
        console.print(files_table)

        # Display options more clearly with larger visible buttons
        option_grid = Table.grid(padding=(1, 6))
        option_grid.add_column()
        option_grid.add_column()
        option_grid.add_column()

        # Row 1: File selection, chunk size, and rescan
        option_grid.add_row(
            f"[bold white][ 1-{len(json_files)} ][/bold white] Select file",
            f"[bold green][  C  ][/bold green] Change chunk size ({format_file_size(active_chunk_size)})",
            "[bold cyan][  S  ][/bold cyan] Rescan folder",
        )

        # Row 2: Search options and quit
        option_grid.add_row(
            "[bold yellow][  F  ][/bold yellow] Full file search",
            "[bold magenta][  O  ][/bold magenta] Search with context",
            "[bold red][  Q  ][/bold red] Quit",
        )

        # Create a panel containing the options grid
        console.print(
            Panel(
                Group(option_grid),
                title="Options",
                border_style="green",
            )
        )
    else:
        print("\nMRF files found:")
        for i, f_path in enumerate(json_files):
            file_stat = f_path.stat()
            size = format_file_size(file_stat.st_size)

            if COLORAMA_AVAILABLE:
                print(
                    f"  {Fore.GREEN}[{i+1}]{Style.RESET_ALL} {Fore.CYAN}{f_path.name}{Style.RESET_ALL} ({size})"
                )
            else:
                print(f"  [{i+1}] {f_path.name} ({size})")

        # Display options in a grid-like format
        print("\nOptions:")
        if COLORAMA_AVAILABLE:

            # Create options with appropriate spacing
            option1 = (
                f"  {Fore.GREEN}[1-{len(json_files)}]{Style.RESET_ALL} Select file"
            )
            option2 = f"  {Fore.GREEN}[C]{Style.RESET_ALL} Change chunk size ({format_file_size(active_chunk_size)})"
            option3 = f"  {Fore.GREEN}[S]{Style.RESET_ALL} Rescan folder"
            option4 = f"  {Fore.GREEN}[F]{Style.RESET_ALL} Full file search"
            option5 = f"  {Fore.GREEN}[O]{Style.RESET_ALL} Search with context"
            option6 = f"  {Fore.GREEN}[Q]{Style.RESET_ALL} Quit"

            # Print options in two rows with proper spacing
            print(option1)
            print(option2)
            print(option3)
            print(option4)
            print(option5)
            print(option6)
        else:
            # Create options with appropriate spacing
            option1 = f"  [1-{len(json_files)}] Select file"
            option2 = f"  [C] Change chunk size ({format_file_size(active_chunk_size)})"
            option3 = "  [S] Rescan folder"
            option4 = "  [F] Full file search"
            option5 = "  [O] Search with context"
            option6 = "  [Q] Quit"

            # Print options in two rows with proper spacing
            print(option1)
            print(option2)
            print(option3)
            print(option4)
            print(option5)
            print(option6)


def format_file_size(size_in_bytes):
    """Format file size in human-readable format."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size_in_bytes < 1024.0:
            break
        size_in_bytes /= 1024.0
    return f"{size_in_bytes:.2f} {unit}"


def format_time(timestamp):
    """Format timestamp into human-readable format."""
    from datetime import datetime

    dt = datetime.fromtimestamp(timestamp)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def perform_full_file_search(json_files):
    """Helper function to perform a full file search."""
    try:
        if RICH_AVAILABLE:
            console.print("\n[bold]Full File Search[/bold]")

            # Create a table for files
            files_table = Table(
                show_header=True, header_style="bold magenta", box=box.SIMPLE
            )
            files_table.add_column("#", style="dim", width=4)
            files_table.add_column("File Name", style="cyan")
            files_table.add_column("Size", justify="right")

            for i, f_path in enumerate(json_files):
                file_stat = f_path.stat()
                size = format_file_size(file_stat.st_size)
                files_table.add_row(str(i + 1), f_path.name, size)

            console.print(files_table)

            file_idx_str = console.input(
                "[bold cyan]Enter file number to search:[/bold cyan] "
            )
            file_idx = int(file_idx_str.strip()) - 1

            if 0 <= file_idx < len(json_files):
                selected_file = json_files[file_idx]
                search_text = console.input(
                    "[bold cyan]Enter text to search for:[/bold cyan] "
                )

                if search_text:
                    file_size = selected_file.stat().st_size
                    console.print(
                        f"\n[bold yellow]Searching for:[/bold yellow] '{search_text}' in '{selected_file.name}' ({format_file_size(file_size)})"
                    )

                    # Use progress bar for files larger than 1MB
                    use_progress = file_size > 1024 * 1024

                    # For smaller files, use console.status for a simpler spinner
                    if not use_progress:
                        with console.status(
                            "[bold green]Searching...[/bold green]", spinner="dots"
                        ):
                            count = search_entire_file(
                                selected_file, search_text, False
                            )
                    else:
                        # For larger files, use the progress bar
                        count = search_entire_file(selected_file, search_text, True)

                    if count > 0:
                        console.print(
                            f"\n[bold green]Found {count} occurrence(s)[/bold green] of '{search_text}' in '{selected_file.name}'."
                        )
                    else:
                        console.print(
                            f"\n[yellow]No occurrences[/yellow] of '{search_text}' found in '{selected_file.name}'."
                        )
                else:
                    console.print(
                        "[yellow]Search cancelled.[/yellow] Empty search text."
                    )
            else:
                console.print("[bold red]Invalid file number.[/bold red]")
        else:
            # Ask for file selection
            file_idx = int(input("Enter file number to search: ").strip()) - 1
            if 0 <= file_idx < len(json_files):
                selected_file = json_files[file_idx]
                file_size = selected_file.stat().st_size
                search_text = input("Enter text to search for: ").strip()

                if search_text:
                    print_styled_message(
                        f"Searching for '{search_text}' in '{selected_file.name}' ({format_file_size(file_size)})...",
                        "info",
                    )

                    # Use progress bar for files larger than 1MB
                    use_progress = file_size > 1024 * 1024
                    count = search_entire_file(selected_file, search_text, use_progress)

                    if count > 0:
                        print_styled_message(
                            f"Found {count} occurrence(s) of '{search_text}' in '{selected_file.name}'.",
                            "success",
                        )
                    else:
                        print_styled_message(
                            f"No occurrences of '{search_text}' found in '{selected_file.name}'.",
                            "warning",
                        )
                else:
                    print_styled_message(
                        "Search cancelled. Empty search text.", "warning"
                    )
            else:
                print_styled_message("Invalid file number.", "error")
    except ValueError:
        print_styled_message("Invalid input. Please enter a valid number.", "error")
    except Exception as e:
        print_styled_message(f"An error occurred during search: {e}", "error")


def perform_occurrence_search(json_files, active_chunk_size):
    """Helper function to perform an occurrence search with context."""
    try:
        if RICH_AVAILABLE:
            console.print("\n[bold]Occurrence Search with Context[/bold]")

            # Create a table for files
            files_table = Table(
                show_header=True, header_style="bold magenta", box=box.SIMPLE
            )
            files_table.add_column("#", style="dim", width=4)
            files_table.add_column("File Name", style="cyan")

            for i, f_path in enumerate(json_files):
                files_table.add_row(str(i + 1), f_path.name)

            console.print(files_table)

            file_idx_str = console.input(
                "[bold cyan]Enter file number to search:[/bold cyan] "
            )
            file_idx = int(file_idx_str.strip()) - 1

            if 0 <= file_idx < len(json_files):
                selected_file = json_files[file_idx]
                search_text = console.input(
                    "[bold cyan]Enter text to search for:[/bold cyan] "
                )

                if search_text:
                    console.print(
                        f"\n[bold yellow]Searching for occurrences of:[/bold yellow] '{search_text}' in '{selected_file.name}'"
                    )
                    search_with_context(selected_file, search_text, active_chunk_size)
                else:
                    console.print(
                        "[yellow]Search cancelled.[/yellow] Empty search text."
                    )
            else:
                console.print("[bold red]Invalid file number.[/bold red]")
        else:
            file_idx = int(input("Enter file number to search: ").strip()) - 1
            if 0 <= file_idx < len(json_files):
                selected_file = json_files[file_idx]
                search_text = input("Enter text to search for: ").strip()

                if search_text:
                    print_styled_message(
                        f"Searching for occurrences of '{search_text}' in '{selected_file.name}'...",
                        "info",
                    )
                    search_with_context(selected_file, search_text, active_chunk_size)
                else:
                    print_styled_message(
                        "Search cancelled. Empty search text.", "warning"
                    )
            else:
                print_styled_message("Invalid file number.", "error")
    except ValueError:
        print_styled_message("Invalid input. Please enter a valid number.", "error")
    except Exception as e:
        print_styled_message(f"An error occurred during search: {e}", "error")


def change_chunk_size(current_size):
    """Helper function to handle changing the chunk size."""
    if RICH_AVAILABLE:
        console.print(
            Panel.fit(
                Text(
                    f"Current chunk size: {format_file_size(current_size)}",
                    style="cyan",
                ),
                title="Change Chunk Size",
                border_style="cyan",
            )
        )

        console.print(
            "[dim]Enter new size (e.g., 1024, 2k, 1m) or press Enter to cancel[/dim]"
        )
        new_size_str = (
            console.input(
                f"[bold cyan]New size[/bold cyan] ([dim]min {format_file_size(MIN_CHUNK_SIZE_BYTES)}, "
                f"max {format_file_size(MAX_CHUNK_SIZE_BYTES)}[/dim]): "
            )
            .strip()
            .lower()
        )
    else:
        print("\nEnter new chunk size in bytes (e.g., 1024, 2k, 1m):")
        new_size_str = (
            input(
                f"New size (min {MIN_CHUNK_SIZE_BYTES}, max {MAX_CHUNK_SIZE_BYTES}): "
            )
            .strip()
            .lower()
        )

    if not new_size_str:
        print_styled_message("Chunk size not changed.", "info")
        return current_size

    try:
        multiplier = 1
        if new_size_str.endswith("k"):
            multiplier = 1024
            new_size_str = new_size_str[:-1]
        elif new_size_str.endswith("m"):
            multiplier = 1024 * 1024
            new_size_str = new_size_str[:-1]

        new_size = int(new_size_str) * multiplier

        if MIN_CHUNK_SIZE_BYTES <= new_size <= MAX_CHUNK_SIZE_BYTES:
            print_styled_message(
                f"Chunk size set to {format_file_size(new_size)} for new file views.",
                "success",
            )
            return new_size
        else:
            print_styled_message(
                f"Invalid size. Must be between {format_file_size(MIN_CHUNK_SIZE_BYTES)} and {format_file_size(MAX_CHUNK_SIZE_BYTES)}.",
                "error",
            )
            return current_size
    except ValueError:
        print_styled_message(
            "Invalid input. Please enter a number (optionally with k/m suffix).",
            "error",
        )
        return current_size


if __name__ == "__main__":
    main()
