
"""
client.py

Terminal-based Battleship client.

Connects to server.py using TCP and newline-delimited JSON messages.

Features:
    - Player registration
    - Lobby waiting
    - Manual ship placement
    - Sending shots
    - Displaying board updates
    - Game results
    - Individual session-token storage
    - Reconnection after unexpected disconnects
    - Rejecting input entered when it is not the player's turn
"""

import argparse
import hashlib
import json
import select
import socket
import sys
import time

from collections import deque
from pathlib import Path

from protocol import (
    FLEET,
    make_message,
    encode_message,
    decode_message,
    parse_coordinate,
    validate_fleet,
    render_board,
)


# ---------------------------------------------------------------------
# Reconnection configuration
# ---------------------------------------------------------------------

RECONNECT_TIMEOUT = 55
RECONNECT_INTERVAL = 2


# ---------------------------------------------------------------------
# Session-token storage
# ---------------------------------------------------------------------

def get_session_file(player_name, hostname, port):
    """Generate a unique session filename for each player and server."""

    session_key = (
        f"{player_name.strip().casefold()}|{hostname}|{port}"
    )

    session_hash = hashlib.sha256(
        session_key.encode("utf-8")
    ).hexdigest()[:16]

    return (
        Path(__file__).resolve().parent
        / f".battleship_session_{session_hash}.json"
    )


def save_session(session_id, player_name, hostname, port):
    """Save the server-issued session token locally."""

    if not session_id:
        return

    session_file = get_session_file(
        player_name,
        hostname,
        port,
    )

    session_data = {
        "session_id": session_id,
        "player_name": player_name,
        "hostname": hostname,
        "port": port,
    }

    try:
        temporary_file = session_file.with_suffix(".tmp")

        with temporary_file.open("w", encoding="utf-8") as file:
            json.dump(session_data, file)

        temporary_file.replace(session_file)

    except OSError as error:
        print(f"\nWarning: Could not save your session: {error}")


def load_session(hostname, port, player_name):
    """Load the session belonging to the specified player and server."""

    session_file = get_session_file(
        player_name,
        hostname,
        port,
    )

    if not session_file.exists():
        return None

    try:
        with session_file.open("r", encoding="utf-8") as file:
            session_data = json.load(file)

        session_id = session_data.get("session_id")

        if not isinstance(session_id, str) or not session_id:
            return None

        return session_data

    except (OSError, json.JSONDecodeError):
        print("\nWarning: The saved session file could not be read.")
        return None


def clear_session(player_name, hostname, port):
    """Remove only the specified player's saved session."""

    session_file = get_session_file(
        player_name,
        hostname,
        port,
    )

    try:
        session_file.unlink(missing_ok=True)

    except OSError as error:
        print(f"\nWarning: Could not remove your session: {error}")


def remember_session(message, player_name, hostname, port):
    """Extract and save a session token from a server message."""

    payload = message.get("payload", {})

    session_id = (
        payload.get("session_id")
        or message.get("session_id")
    )

    if session_id:
        save_session(
            session_id,
            player_name,
            hostname,
            port,
        )

    return session_id


# ---------------------------------------------------------------------
# Server connection and message handling
# ---------------------------------------------------------------------

class MessageConnection:
    """
    Manage a TCP connection using newline-delimited JSON messages.

    TCP is a byte stream, so one recv() does not necessarily contain
    exactly one complete message. This class buffers incoming bytes
    and separates complete messages using newline delimiters.
    """


    def __init__(self, hostname, port):
        # Resolve the hostname explicitly to an IPv4 address.
        try:
            server_ip = socket.gethostbyname(hostname)

        except socket.gaierror as error:
            raise ConnectionError(
                f"Could not resolve server hostname '{hostname}'. "
                "Check your Cisco router's DNS configuration."
            ) from error

        # Create an IPv4 TCP socket.
        self.socket = socket.socket(
            socket.AF_INET,
            socket.SOCK_STREAM,
        )

        # Set a timeout while establishing the connection.
        self.socket.settimeout(5)

        try:
            self.socket.connect((server_ip, port))

        except OSError:
            self.socket.close()
            raise

        # Return to blocking mode for normal game communication.
        self.socket.settimeout(None)

        self.input_buffer = b""
        self.pending_messages = deque()

    def send(self, message):
        """Encode and send one complete protocol message."""

        self.socket.sendall(
            encode_message(message)
        )

    def receive(self):
        """Return the next complete protocol message."""

        if self.pending_messages:
            return self.pending_messages.popleft()

        while True:

            while b"\n" not in self.input_buffer:

                received_data = self.socket.recv(4096)

                if not received_data:
                    raise ConnectionError(
                        "The server closed the connection."
                    )

                self.input_buffer += received_data

            raw_message, self.input_buffer = (
                self.input_buffer.split(b"\n", 1)
            )

            if not raw_message.strip():
                continue

            return decode_message(raw_message)

    def close(self):
        """Close the TCP connection."""

        try:
            self.socket.close()

        except OSError:
            pass


# ---------------------------------------------------------------------
# General display helpers
# ---------------------------------------------------------------------

def print_separator():
    """Print a visual separator in the terminal."""

    print("-" * 55)


def print_error(message):
    """Display an error returned by the server."""

    print(f"\nERROR: {message}")


def display_message(message):
    """Display a server-provided informational message."""

    payload = message.get("payload", {})
    text = payload.get("message")

    if text:
        print(f"\n{text}")


def handle_notification(message):
    """Display notifications about the other player's connection."""

    msg_type = message.get("msg_type")

    if msg_type == "OPPONENT_DISCONNECTED":
        print_separator()
        print("Your opponent has disconnected.")
        print(
            "The server is preserving the game while "
            "they have time to reconnect."
        )
        print_separator()
        return True

    if msg_type == "OPPONENT_RECONNECTED":
        print_separator()
        print("Your opponent has reconnected!")
        print("The game can continue.")
        print_separator()
        return True

    return False


# ---------------------------------------------------------------------
# Player registration
# ---------------------------------------------------------------------

def connect_player(
    connection,
    player_name,
    hostname,
    port,
):
    """Send CONNECT and wait for the server to assign a player ID."""

    connection.send(
        make_message(
            "CONNECT",
            payload={
                "player_name": player_name
            },
        )
    )

    print("\nConnecting to the Battleship server...")

    while True:

        message = connection.receive()
        msg_type = message.get("msg_type")
        payload = message.get("payload", {})

        remember_session(
            message,
            player_name,
            hostname,
            port,
        )

        if msg_type == "LOBBY_WAIT":
            player_id = (
                message.get("player_id")
                or payload.get("player_id")
            )

            display_message(message)

            if player_id is not None:
                print(f"\nYou are Player {player_id}.")
                return player_id, None

        elif msg_type in ("STATE_UPDATE", "CONNECT_SUCCESS"):
            player_id = (
                message.get("player_id")
                or payload.get("player_id")
            )

            if player_id is not None:
                print(f"\nYou are Player {player_id}.")

                if msg_type == "STATE_UPDATE":
                    return player_id, message

                return player_id, None

        elif msg_type == "ERROR":
            raise ConnectionError(
                payload.get(
                    "message",
                    "Connection rejected.",
                )
            )

        elif msg_type == "GAME_OVER":
            raise ConnectionError(
                "The game has already ended."
            )


# ---------------------------------------------------------------------
# Reconnecting an existing player
# ---------------------------------------------------------------------

class SessionExpired(ConnectionError):
    """Raised when the server no longer recognizes a saved session."""


def reconnect_player(
    connection,
    session_id,
    player_name,
    hostname,
    port,
):
    """Reconnect using the previously saved session token."""

    connection.send(
        make_message(
            "RECONNECT",
            payload={
                "session_id": session_id
            },
        )
    )

    print("\nAttempting to restore your Battleship session...")

    while True:

        message = connection.receive()
        msg_type = message.get("msg_type")
        payload = message.get("payload", {})

        remember_session(
            message,
            player_name,
            hostname,
            port,
        )

        if msg_type == "RECONNECT_SUCCESS":
            player_id = (
                message.get("player_id")
                or payload.get("player_id")
            )

            if player_id is None:
                raise ConnectionError(
                    "The server did not provide your player ID."
                )

            print_separator()
            print("RECONNECTION SUCCESSFUL")
            print(f"You are Player {player_id} again.")
            print("Your previous game state has been restored.")
            print_separator()

            return player_id

        elif msg_type == "RECONNECT_FAILED":
            raise SessionExpired(
                payload.get(
                    "message",
                    "The server could not restore your session.",
                )
            )

        elif msg_type == "ERROR":
            raise SessionExpired(
                payload.get(
                    "message",
                    "The server rejected the reconnect request.",
                )
            )

        elif msg_type == "GAME_OVER":
            display_game_over(payload)
            raise SessionExpired(
                "The game has already ended."
            )


def attempt_reconnection(
    session_data,
    hostname,
    port,
):
    """Retry reconnecting until the server's grace period expires."""

    session_id = session_data["session_id"]
    player_name = session_data.get("player_name", "Player")

    start_time = time.monotonic()

    print_separator()
    print(
        f"Attempting to reconnect for up to "
        f"{RECONNECT_TIMEOUT} seconds..."
    )
    print_separator()

    while time.monotonic() - start_time < RECONNECT_TIMEOUT:

        connection = None

        try:
            connection = MessageConnection(
                hostname,
                port,
            )

            player_id = reconnect_player(
                connection,
                session_id,
                player_name,
                hostname,
                port,
            )

            while True:

                message = connection.receive()

                remember_session(
                    message,
                    player_name,
                    hostname,
                    port,
                )

                msg_type = message.get("msg_type")

                if handle_notification(message):
                    continue

                if msg_type == "STATE_UPDATE":
                    print("\nYour previous game state is ready.")
                    return connection, player_id, message

                if msg_type == "GAME_OVER":
                    display_game_over(
                        message.get("payload", {})
                    )

                    clear_session(
                        player_name,
                        hostname,
                        port,
                    )

                    connection.close()
                    return None, None, None

                if msg_type == "RECONNECT_FAILED":
                    raise SessionExpired(
                        message.get("payload", {}).get(
                            "message",
                            "The server rejected the reconnect request.",
                        )
                    )

        except SessionExpired:
            if connection is not None:
                connection.close()

            raise

        except (ConnectionError, OSError) as error:

            if connection is not None:
                connection.close()

            remaining = (
                RECONNECT_TIMEOUT
                - (time.monotonic() - start_time)
            )

            if remaining <= 0:
                break

            print(f"\nReconnect attempt failed: {error}")
            print(
                f"Trying again in {RECONNECT_INTERVAL} seconds..."
            )

            time.sleep(
                min(RECONNECT_INTERVAL, remaining)
            )

    raise SessionExpired(
        "The reconnection window expired. "
        "The server may have declared a forfeit."
    )


# ---------------------------------------------------------------------
# Waiting for game stages
# ---------------------------------------------------------------------

def wait_for_ship_placement(connection):
    """Wait until the server reports that both players are connected."""

    print("\nWaiting for another player...")

    while True:

        message = connection.receive()
        msg_type = message.get("msg_type")
        payload = message.get("payload", {})

        if handle_notification(message):
            continue

        if msg_type == "STATE_UPDATE":

            if payload.get("stage") == "placing_ships":
                print("\nBoth players are connected!")
                print("It's time to place your ships.")
                return message

            if payload.get("stage") == "game_over":
                display_game_over(payload)
                return message

        elif msg_type == "LOBBY_WAIT":
            display_message(message)

        elif msg_type == "ERROR":
            print_error(
                payload.get(
                    "message",
                    "Unknown server error.",
                )
            )

        elif msg_type == "GAME_OVER":
            display_game_over(payload)
            return message


# ---------------------------------------------------------------------
# Manual ship placement
# ---------------------------------------------------------------------

def prompt_ship_placement():
    """Ask the player to manually position all five ships."""

    print_separator()
    print("SHIP PLACEMENT")
    print_separator()

    print("Place each ship using the following format:")
    print("  Starting coordinate: A1 through J10")
    print("  Orientation: H for horizontal, V for vertical")
    print("\nYour fleet:")

    for ship_name, length in FLEET.items():
        print(f"  {ship_name}: {length} spaces")

    while True:

        ship_list = []

        for ship_name, length in FLEET.items():

            print_separator()
            print(f"Placing {ship_name} ({length} spaces)")

            while True:

                start = input(
                    f"Starting coordinate for {ship_name}: "
                ).strip().upper()

                try:
                    parse_coordinate(start)
                    break

                except ValueError as error:
                    print(f"Invalid coordinate: {error}")

            while True:

                orientation = input(
                    "Orientation (H/V): "
                ).strip().upper()

                if orientation in ("H", "V"):
                    break

                print("Please enter H or V.")

            ship_list.append(
                {
                    "name": ship_name,
                    "start": start,
                    "orientation": orientation,
                }
            )

        valid, error_text, placements = validate_fleet(ship_list)

        if valid:
            print("\nYour fleet is valid!")
            return ship_list

        print(f"\nInvalid fleet: {error_text}")
        print("Let's enter your placements again.")


def place_ships(connection):
    """Submit the complete fleet to the server."""

    while True:

        ship_list = prompt_ship_placement()

        connection.send(
            make_message(
                "PLACE_SHIPS",
                payload={
                    "ships": ship_list
                },
            )
        )

        print("\nSubmitting your fleet to the server...")

        while True:

            message = connection.receive()
            msg_type = message.get("msg_type")
            payload = message.get("payload", {})

            if handle_notification(message):
                continue

            if msg_type == "ERROR":
                print_error(
                    payload.get(
                        "message",
                        "Fleet rejected.",
                    )
                )

                print("Please correct your placements.")
                break

            if msg_type == "STATE_UPDATE":

                stage = payload.get("stage")

                if stage in (
                    "waiting_for_opponent",
                    "placing_ships",
                    "playing",
                    "game_over",
                ):
                    print("\nYour fleet was accepted!")
                    return message

            if msg_type == "GAME_OVER":
                display_game_over(payload)
                return message


def wait_for_game_start(connection):
    """Wait for the server to start the game."""

    print("\nWaiting for both fleets to be accepted...")

    while True:

        message = connection.receive()
        msg_type = message.get("msg_type")
        payload = message.get("payload", {})

        if handle_notification(message):
            continue

        if msg_type == "GAME_START":
            print_separator()
            print("BATTLESHIPS!")
            print_separator()
            display_message(message)

        elif msg_type == "STATE_UPDATE":

            if payload.get("stage") == "playing":
                return message

            if payload.get("stage") == "game_over":
                display_game_over(payload)
                return message

        elif msg_type == "ERROR":
            print_error(
                payload.get(
                    "message",
                    "Unknown server error.",
                )
            )

        elif msg_type == "GAME_OVER":
            display_game_over(payload)
            return message


# ---------------------------------------------------------------------
# Board display
# ---------------------------------------------------------------------

def convert_cells(cell_list):
    """Convert JSON [row, column] lists into Python tuples."""

    return {
        (cell[0], cell[1])
        for cell in cell_list
    }


def display_boards(payload):
    """Display the player's own board and opponent tracking board."""

    your_board = payload.get("your_board", {})
    opponent_board = payload.get("opponent_board", {})

    own_ships = convert_cells(
        your_board.get("ships", [])
    )

    incoming_hits = convert_cells(
        your_board.get("hits", [])
    )

    incoming_misses = convert_cells(
        your_board.get("misses", [])
    )

    outgoing_hits = convert_cells(
        opponent_board.get("hits", [])
    )

    outgoing_misses = convert_cells(
        opponent_board.get("misses", [])
    )

    print_separator()
    print("YOUR BOARD")
    print("S = Your ship | X = Your ship hit | o = Incoming miss")

    print(
        render_board(
            ship_cells=own_ships,
            hit_cells=incoming_hits,
            miss_cells=incoming_misses,
            reveal_ships=True,
        )
    )

    print_separator()
    print("OPPONENT'S BOARD")
    print("X = Your hit | o = Your miss | ~ = Unknown")

    print(
        render_board(
            hit_cells=outgoing_hits,
            miss_cells=outgoing_misses,
            reveal_ships=False,
        )
    )

    print_separator()


def display_last_move(payload):
    """Display the most recent shot result."""

    last_move = payload.get("last_move")

    if not last_move:
        return

    coordinate = last_move.get("coordinate")
    result = last_move.get("result")
    player_id = last_move.get("player_id")
    sunk_ship = last_move.get("sunk_ship")

    if result == "HIT":
        print(f"Player {player_id} hit at {coordinate}!")

        if sunk_ship:
            print(f"They sank your {sunk_ship}!")

    elif result == "MISS":
        print(f"Player {player_id} missed at {coordinate}.")


def display_state(payload):
    """Display the boards and current turn information."""

    display_last_move(payload)
    display_boards(payload)

    active_player = payload.get("active_player")

    if active_player is not None:
        print(f"It is Player {active_player}'s turn.")


# ---------------------------------------------------------------------
# Taking a turn
# ---------------------------------------------------------------------

def prompt_shot():
    """Ask the player for a coordinate to fire at."""

    while True:

        coordinate = input(
            "\nEnter a coordinate to fire at (A1-J10), "
            "or Q to quit: "
        ).strip().upper()

        if coordinate == "Q":
            return None

        try:
            row, column = parse_coordinate(coordinate)
            return row, column

        except ValueError as error:
            print(f"Invalid coordinate: {error}")


def receive_while_waiting_for_turn(connection):
    """
    Wait for a server message while monitoring terminal input.

    If the player enters a coordinate before their turn, consume
    that input and reject it instead of allowing the terminal
    to buffer it for their next turn.

    This uses select() to monitor the server socket and stdin.
    """

    while True:

        # If a complete message is already buffered, process it.
        if b"\n" in connection.input_buffer:
            return connection.receive()

        # Wait for either server data or terminal input.
        readable, _, _ = select.select(
            [connection.socket, sys.stdin],
            [],
            [],
        )

        # Check terminal input first. This prevents a coordinate
        # entered during the opponent's turn from being saved
        # for the next time input() is called.
        if sys.stdin in readable:

            attempted_input = sys.stdin.readline()

            if not attempted_input:
                raise KeyboardInterrupt

            if attempted_input.strip():
                print("\nMOVE REJECTED!")
                print("It is not your turn.")
                print("Please wait until your turn is announced.")

        # Process a server message if one is available.
        if connection.socket in readable:
            return connection.receive()


# ---------------------------------------------------------------------
# Game result handling
# ---------------------------------------------------------------------

def display_game_over(payload):
    """Display the winner and the reason the game ended."""

    print_separator()
    print("GAME OVER")
    print_separator()

    winner_name = payload.get("winner_name", "Unknown")
    winner_id = payload.get("winner_id")
    reason = payload.get("reason", "")

    print(f"Winner: {winner_name} (Player {winner_id})")

    if reason:
        print(reason)

    print_separator()


# ---------------------------------------------------------------------
# Main game loop
# ---------------------------------------------------------------------

def run_game(connection, player_id, initial_state=None):
    """
    Process state updates and let the player take turns.

    The client only prompts for a shot when the server identifies
    this player's ID as the active player.

    While waiting for the opponent, terminal input is monitored
    and rejected instead of being buffered for the next turn.

    Returns:
        "game_over" when the server ends the game.
        "quit" when the player chooses Q.
    """

    print("\nThe game is ready!")

    next_message = initial_state

    while True:

        if next_message is not None:
            message = next_message
            next_message = None
        else:
            message = connection.receive()

        msg_type = message.get("msg_type")
        payload = message.get("payload", {})

        if handle_notification(message):
            continue

        if msg_type == "GAME_OVER":
            display_game_over(payload)
            return "game_over"

        if msg_type == "ERROR":
            print_error(
                payload.get(
                    "message",
                    "Unknown server error.",
                )
            )
            continue

        if msg_type != "STATE_UPDATE":
            continue

        if payload.get("stage") == "game_over":
            display_game_over(payload)
            return "game_over"

        display_state(payload)

        active_player = payload.get("active_player")

        # ---------------------------------------------------------
        # NEW: Wait for the opponent's turn without buffering input.
        # ---------------------------------------------------------

        if active_player != player_id:

            print("\nWaiting for your turn...")

            while True:

                waiting_message = (
                    receive_while_waiting_for_turn(connection)
                )

                waiting_type = waiting_message.get("msg_type")
                waiting_payload = waiting_message.get(
                    "payload",
                    {},
                )

                # Connection notifications do not change the turn.
                if handle_notification(waiting_message):
                    continue

                if waiting_type == "GAME_OVER":
                    display_game_over(waiting_payload)
                    return "game_over"

                if waiting_type == "ERROR":
                    print_error(
                        waiting_payload.get(
                            "message",
                            "Unknown server error.",
                        )
                    )
                    continue

                if waiting_type == "STATE_UPDATE":

                    # Save the update so the outer loop can display
                    # the new board and determine whose turn it is.
                    next_message = waiting_message
                    break

            continue

        # ---------------------------------------------------------
        # It is this player's turn.
        # ---------------------------------------------------------

        print("\nYour turn!")

        while True:

            shot = prompt_shot()

            if shot is None:
                return "quit"

            row, column = shot

            connection.send(
                make_message(
                    "MOVE",
                    payload={
                        "row": row,
                        "col": column,
                    },
                )
            )

            response = connection.receive()
            response_type = response.get("msg_type")
            response_payload = response.get("payload", {})

            if handle_notification(response):
                continue

            if response_type == "ERROR":
                print_error(
                    response_payload.get(
                        "message",
                        "The server rejected your move.",
                    )
                )

                # The turn was not changed, so prompt again.
                continue

            if response_type == "GAME_OVER":
                display_game_over(response_payload)
                return "game_over"

            if response_type == "STATE_UPDATE":
                # Process the new state in the outer loop.
                next_message = response
                break


# ---------------------------------------------------------------------
# Resuming a game
# ---------------------------------------------------------------------

def board_contains_ships(payload):
    """Determine whether the server reports ships on this player's board."""

    your_board = payload.get("your_board", {})
    ships = your_board.get("ships", [])

    return bool(ships)


def resume_game(connection, player_id, initial_state=None):
    """
    Determine which part of the game the player should resume.

    Prevents a returning player from being asked to place ships
    again if the server already has their fleet.
    """

    state_message = initial_state

    while True:

        if state_message is None:
            state_message = wait_for_ship_placement(connection)

        msg_type = state_message.get("msg_type")
        payload = state_message.get("payload", {})

        if msg_type == "GAME_OVER":
            display_game_over(payload)
            return "game_over"

        if msg_type != "STATE_UPDATE":
            state_message = None
            continue

        stage = payload.get("stage")

        if stage == "game_over":
            display_game_over(payload)
            return "game_over"

        if stage == "playing":
            return run_game(
                connection,
                player_id,
                initial_state=state_message,
            )

        if stage == "placing_ships":

            if board_contains_ships(payload):
                print(
                    "\nYour previously submitted fleet "
                    "has been restored."
                )

                state_message = wait_for_game_start(connection)
                continue

            state_message = place_ships(connection)
            continue

        if stage == "waiting_for_opponent":
            print(
                "\nYour fleet is already registered. "
                "Waiting for your opponent..."
            )

            state_message = wait_for_game_start(connection)
            continue

        state_message = None


# ---------------------------------------------------------------------
# Command-line entry point
# ---------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Battleship terminal client."
    )

    parser.add_argument(
        "-i",
        "--hostname",
        default="127.0.0.1",
        help="Server IP address (default: 127.0.0.1).",
    )

    parser.add_argument(
        "-p",
        "--port",
        type=int,
        default=5000,
        help="Server port (default: 5000).",
    )

    args = parser.parse_args()

    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")

    connection = None

    player_name = input(
        "Enter your player name: "
    ).strip()

    if not player_name:
        player_name = "Player"

    session_data = load_session(
        args.hostname,
        args.port,
        player_name,
    )

    try:

        # Check for an existing session.
        if session_data is not None:

            print("\nA saved Battleship session was found.")

            reconnect_choice = input(
                "Would you like to reconnect to that game? (Y/n): "
            ).strip().lower()

            if reconnect_choice in ("n", "no"):

                clear_session(
                    player_name,
                    args.hostname,
                    args.port,
                )

                session_data = None

        # Initial connection or reconnection.
        if session_data is not None:

            connection, player_id, initial_state = (
                attempt_reconnection(
                    session_data,
                    args.hostname,
                    args.port,
                )
            )

            if connection is None:
                return

        else:

            connection = MessageConnection(
                args.hostname,
                args.port,
            )

            player_id, initial_state = connect_player(
                connection,
                player_name,
                args.hostname,
                args.port,
            )

        # Continue playing.
        while True:

            try:
                result = resume_game(
                    connection,
                    player_id,
                    initial_state,
                )

                if result == "game_over":

                    clear_session(
                        player_name,
                        args.hostname,
                        args.port,
                    )

                    break

                if result == "quit":

                    print(
                        "\nLeaving the game. Your session token "
                        "will be preserved so you can reconnect "
                        "during the grace period."
                    )

                    try:
                        connection.send(
                            make_message("DISCONNECT")
                        )
                    except OSError:
                        pass

                    break

            except (ConnectionError, OSError) as error:

                print(f"\nConnection problem: {error}")

                connection.close()
                connection = None

                session_data = load_session(
                    args.hostname,
                    args.port,
                    player_name,
                )

                if session_data is None:
                    print(
                        "No saved session token is available. "
                        "Unable to reconnect."
                    )
                    break

                connection, player_id, initial_state = (
                    attempt_reconnection(
                        session_data,
                        args.hostname,
                        args.port,
                    )
                )

                if connection is None:
                    break

    except SessionExpired as error:

        print(f"\nUnable to reconnect: {error}")

        clear_session(
            player_name,
            args.hostname,
            args.port,
        )

    except (ConnectionError, OSError) as error:

        print(f"\nConnection problem: {error}")

    except KeyboardInterrupt:

        print("\nLeaving the game...")

        print(
            "Your saved session may allow you to reconnect "
            "during the server's grace period."
        )

    finally:

        if connection is not None:
            connection.close()

        print("\nClient disconnected.")


if __name__ == "__main__":
    main()
