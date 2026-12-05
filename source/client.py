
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
"""

import argparse
import hashlib
import json
import socket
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

# The server allows 60 seconds for a disconnected player to return.
# We use a slightly shorter client timeout to avoid racing the server.
RECONNECT_TIMEOUT = 55

# Seconds between reconnection attempts.
RECONNECT_INTERVAL = 2


# ---------------------------------------------------------------------
# Session-token storage
# ---------------------------------------------------------------------

def get_session_file(player_name, hostname, port):
    """
    Generate a unique session filename for each player and server.

    This prevents multiple clients running from the same directory
    from overwriting each other's reconnection tokens.
    """

    session_key = (
        f"{player_name.strip().casefold()}|{hostname}|{port}"
    )

    # Hash the player/server combination to create a safe filename.
    session_hash = hashlib.sha256(
        session_key.encode("utf-8")
    ).hexdigest()[:16]

    return (
        Path(__file__).resolve().parent
        / f".battleship_session_{session_hash}.json"
    )


def save_session(session_id, player_name, hostname, port):
    """
    Save the server-issued session token locally.

    Each player/server combination receives its own session file.
    """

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
        # Write to a temporary file before replacing the old file.
        temporary_file = session_file.with_suffix(".tmp")

        with temporary_file.open("w", encoding="utf-8") as file:
            json.dump(session_data, file)

        temporary_file.replace(session_file)

    except OSError as error:
        print(
            f"\nWarning: Could not save your session: {error}"
        )


def load_session(hostname, port, player_name):
    """
    Load the session belonging to the specified player and server.

    Returns the session dictionary, or None if no usable session
    is available.
    """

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
        print(
            "\nWarning: The saved session file could not be read."
        )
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
        print(
            f"\nWarning: Could not remove your session: {error}"
        )


def remember_session(message, player_name, hostname, port):
    """
    Extract and save a session token from a server message.

    The server may include the token in the message payload or
    at the top level of the message.
    """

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
        self.socket = socket.create_connection(
            (hostname, port),
            timeout=5,
        )

        # Remove the connection timeout after connecting.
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
    """
    Display notifications about the other player's connection.

    Returns True if the message was a notification.
    """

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
    """
    Send CONNECT and wait for the server to assign a player ID.

    Returns:
        player_id
        Any STATE_UPDATE received during registration.
    """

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
    """
    Send RECONNECT using the previously saved session token.

    The server should associate the new TCP connection with the
    original player record.
    """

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
    """
    Retry reconnecting until the server's grace period expires.

    Each attempt creates a new TCP connection and sends the saved
    session token.
    """

    session_id = session_data["session_id"]
    player_name = session_data.get("player_name", "Player")

    start_time = time.monotonic()

    print_separator()
    print("CONNECTION LOST")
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

            # The server sends the restored state after success.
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
                    print(
                        "\nYour previous game state is ready."
                    )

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

            print(
                f"\nReconnect attempt failed: {error}"
            )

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
    """
    Wait until the server reports that both players are connected.

    Returns the STATE_UPDATE message reporting the new stage.
    """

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
    """
    Ask the player to manually position all five ships.

    The player enters a starting coordinate and orientation for
    each ship. The complete fleet is validated before it is returned.
    """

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

        # Validate the complete fleet, including overlaps and boundaries.
        valid, error_text, placements = validate_fleet(ship_list)

        if valid:
            print("\nYour fleet is valid!")
            return ship_list

        print(f"\nInvalid fleet: {error_text}")
        print("Let's enter your placements again.")


def place_ships(connection):
    """
    Submit the complete fleet to the server.

    If the server rejects the fleet, allow the player to correct it.

    Returns the first state update received after fleet submission.
    """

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
    """
    Wait for the server to start the game.

    Returns the first STATE_UPDATE reporting active gameplay,
    or a GAME_OVER message if the game ends first.
    """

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
        print(
            f"Player {player_id} hit at {coordinate}!"
        )

        if sunk_ship:
            print(f"They sank your {sunk_ship}!")

    elif result == "MISS":
        print(
            f"Player {player_id} missed at {coordinate}."
        )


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
    """
    Ask the player for a coordinate to fire at.

    Returns zero-based row and column values.
    """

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

    initial_state allows the client to display the latest server
    state immediately after a successful reconnection.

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

        # It is not this client's turn, so wait for another update.
        if active_player != player_id:
            continue

        print("\nYour turn!")

        # Keep prompting if the server rejects a shot.
        # A valid shot will cause the server to send a new state.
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
                # The server may notify us while we are waiting.
                # Continue waiting for the move response.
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
    """
    Determine whether the server reports ships on this player's board.

    A non-empty ships list indicates that fleet placement has
    already been completed.
    """

    your_board = payload.get("your_board", {})

    ships = your_board.get("ships", [])

    return bool(ships)


def resume_game(connection, player_id, initial_state=None):
    """
    Determine which part of the game the player should resume.

    This function is used after both initial connection and
    successful reconnection.

    It prevents a returning player from being asked to place ships
    again if the server already has their fleet.
    """

    state_message = initial_state

    while True:

        # If no state update is available, wait for the lobby to
        # report that both players are connected.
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
                # The player already submitted their fleet.
                print(
                    "\nYour previously submitted fleet "
                    "has been restored."
                )

                state_message = wait_for_game_start(connection)
                continue

            # No ships are present, so placement still needs to happen.
            state_message = place_ships(connection)
            continue

        if stage == "waiting_for_opponent":
            print(
                "\nYour fleet is already registered. "
                "Waiting for your opponent..."
            )

            state_message = wait_for_game_start(connection)
            continue

        # If the server sends an unfamiliar stage, wait for its
        # next update rather than assuming the game has started.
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

    # Ask for the player name before looking for a saved session.
    # This lets each player retrieve their own token.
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

        # ---------------------------------------------------------
        # Check for an existing session
        # ---------------------------------------------------------

        if session_data is not None:

            print(
                "\nA saved Battleship session was found."
            )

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

        # ---------------------------------------------------------
        # Initial connection or reconnection
        # ---------------------------------------------------------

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

        # ---------------------------------------------------------
        # Continue playing
        # ---------------------------------------------------------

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

                    # A normal DISCONNECT tells the server to start
                    # the same reconnection grace period.
                    try:
                        connection.send(
                            make_message("DISCONNECT")
                        )
                    except OSError:
                        pass

                    break

            except (ConnectionError, OSError) as error:

                print(
                    f"\nConnection problem: {error}"
                )

                # Close the old socket. The server should detect
                # the disconnect and begin the grace period.
                connection.close()
                connection = None

                # Reload this player's own saved session.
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

                # Try to restore the original player record.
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
