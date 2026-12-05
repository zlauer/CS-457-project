
"""
server.py

Authoritative Battleship server.

Uses:
    - TCP sockets
    - selectors for non-blocking I/O
    - newline-delimited JSON messages
    - protocol.py for shared message and fleet validation

The server manages:
    - Player connections and the lobby
    - Ship placement
    - Turns, shots, hits, and wins
    - Temporary disconnects and player reconnection

Reconnection behavior:
    - Each player receives a unique session token.
    - Disconnected players remain in server memory.
    - Players have 60 seconds to reconnect.
    - A valid token restores the original player record.
    - An expired reconnection window results in a forfeit
      if the game has already started.

Important:
    Game state is preserved only while this server process
    remains running. It is not saved across server restarts.
"""

import argparse
import hmac
import json
import secrets
import selectors
import socket
import time

from protocol import (
    BOARD_SIZE,
    FLEET,
    make_message,
    encode_message,
    decode_message,
    validate_fleet,
    format_coordinate,
    validate_client_message,
)


# ---------------------------------------------------------------------
# Server configuration and game state
# ---------------------------------------------------------------------

HOST = "0.0.0.0"
DEFAULT_PORT = 5000

# A disconnected player has this many seconds to reconnect.
RECONNECT_TIMEOUT = 60

selector = selectors.DefaultSelector()

# Player information is stored by server-assigned player ID.
#
# Disconnected players remain in this dictionary until their
# reconnection deadline expires.
players = {}

game_started = False
game_over = False
active_player = None

# The most recent move is included in state updates so both clients
# can display what happened.
last_move = None


# ---------------------------------------------------------------------
# Socket output helpers
# ---------------------------------------------------------------------

def queue_message(client_socket, client_data, message):
    """Add a message to a connected client's output buffer."""

    # A disconnected player does not currently have a socket.
    if client_socket is None:
        return

    encoded = encode_message(message)
    client_data["output_buffer"] += encoded

    try:
        selector.modify(
            client_socket,
            selectors.EVENT_READ | selectors.EVENT_WRITE,
            client_data,
        )

    except (KeyError, ValueError, OSError):
        # The client may already have disconnected.
        pass


def send_to_player(player_id, msg_type, payload=None):
    """Send a protocol message to one connected player."""

    player = players.get(player_id)

    if player is None or not player["connected"]:
        return

    client_socket = player["socket"]

    if client_socket is None:
        return

    message = make_message(
        msg_type,
        player_id=player_id,
        payload=payload,
    )

    queue_message(
        client_socket,
        player,
        message,
    )


def broadcast_message(msg_type, payload=None):
    """Send the same protocol message to every connected player."""

    for player_id in list(players):
        send_to_player(player_id, msg_type, payload)


# ---------------------------------------------------------------------
# Board and state helpers
# ---------------------------------------------------------------------

def serialize_cells(cells):
    """Convert (row, column) tuples into JSON-friendly lists."""

    return [
        [row, column]
        for row, column in sorted(cells)
    ]


def get_player_board(player_id):
    """Build the player's own board information."""

    player = players[player_id]

    ship_cells = set()

    for cells in player["fleet"].values():
        ship_cells.update(cells)

    opponent_id = 2 if player_id == 1 else 1
    opponent = players.get(opponent_id)

    incoming_hits = set()
    incoming_misses = set()

    if opponent is not None:
        incoming_hits = opponent["hits"]
        incoming_misses = opponent["shots"] - opponent["hits"]

    return {
        "ships": serialize_cells(ship_cells),
        "hits": serialize_cells(incoming_hits),
        "misses": serialize_cells(incoming_misses),
    }


def get_opponent_board(player_id):
    """Build a hidden view of the opponent's board."""

    player = players[player_id]

    return {
        "hits": serialize_cells(player["hits"]),
        "misses": serialize_cells(
            player["shots"] - player["hits"]
        ),
    }


def send_state_update():
    """Send personalized state updates to connected players."""

    for player_id, player in list(players.items()):

        # Do not attempt to send data over a disconnected socket.
        if not player["connected"]:
            continue

        if game_over:
            stage = "game_over"

        elif game_started:
            stage = "playing"

        elif len(players) == 2:

            if player["ready"]:
                stage = "waiting_for_opponent"
            else:
                stage = "placing_ships"

        else:
            stage = "waiting_for_players"

        payload = {
            "stage": stage,
            "active_player": active_player,
            "your_board": get_player_board(player_id),
            "opponent_board": get_opponent_board(player_id),
            "last_move": last_move,

            # The client can save this token for later reconnection.
            "session_id": player["session_id"],
        }

        opponent_id = 2 if player_id == 1 else 1
        opponent = players.get(opponent_id)

        payload["opponent_name"] = (
            opponent["name"] if opponent else None
        )

        send_to_player(
            player_id,
            "STATE_UPDATE",
            payload,
        )


# ---------------------------------------------------------------------
# Player record creation
# ---------------------------------------------------------------------

def create_player_record(client_socket, client_data, player_id, name):
    """
    Register a new player.

    The player's game information and connection information are
    stored together so the same record can be retained after a
    temporary disconnect.
    """

    client_data["player_id"] = player_id
    client_data["name"] = name

    client_data["fleet"] = {}
    client_data["shots"] = set()
    client_data["hits"] = set()
    client_data["ready"] = False

    client_data["connected"] = True
    client_data["socket"] = client_socket

    # Generate a cryptographically secure token for reconnection.
    client_data["session_id"] = secrets.token_urlsafe(32)

    # No timeout is active while the player is connected.
    client_data["disconnect_deadline"] = None

    return client_data


# ---------------------------------------------------------------------
# Lobby and initial connection handling
# ---------------------------------------------------------------------

def handle_connect(client_socket, client_data, message):
    """Register a new player and assign their server-side ID."""

    if client_data["player_id"] is not None:
        send_to_client_error(
            client_socket,
            client_data,
            "You are already registered.",
        )
        return

    if game_started or game_over or len(players) >= 2:
        send_to_client_error(
            client_socket,
            client_data,
            "The game is full or has already started.",
        )

        client_data["close_after_write"] = True
        return

    payload = message.get("payload", {})
    player_name = payload.get("player_name", "Player")

    if not isinstance(player_name, str):
        player_name = "Player"

    player_name = player_name.strip()[:20] or "Player"

    # Find the first available player slot.
    player_id = next(
        pid for pid in (1, 2)
        if pid not in players
    )

    player = create_player_record(
        client_socket,
        client_data,
        player_id,
        player_name,
    )

    players[player_id] = player

    print(
        f"{player_name} connected as Player {player_id}."
    )

    if len(players) == 1:

        # Include the session token in the initial response.
        send_to_player(
            player_id,
            "LOBBY_WAIT",
            {
                "message": "Waiting for another player.",
                "session_id": player["session_id"],
            },
        )

    else:

        print(
            "Both players connected. "
            "Ship placement can begin."
        )

        send_state_update()


def send_to_client_error(client_socket, client_data, error_text):
    """Send an ERROR message, including to an unregistered client."""

    player_id = client_data["player_id"]

    message = make_message(
        "ERROR",
        player_id=player_id,
        payload={"message": error_text},
    )

    queue_message(
        client_socket,
        client_data,
        message,
    )


# ---------------------------------------------------------------------
# Reconnection handling
# ---------------------------------------------------------------------

def handle_reconnect(client_socket, client_data, message):
    """
    Restore a disconnected player using their session token.

    The original player dictionary is reused. This preserves the
    player's fleet, shots, hits, readiness, and player ID.
    """

    if client_data["player_id"] is not None:
        send_to_client_error(
            client_socket,
            client_data,
            "This connection is already registered.",
        )
        return

    session_id = message.get("payload", {}).get("session_id")

    if not isinstance(session_id, str):
        send_reconnect_failed(
            client_socket,
            client_data,
            "A valid session token is required.",
        )
        return

    # Find the player whose saved session token matches.
    matching_player = None

    for player in players.values():

        if hmac.compare_digest(
            player["session_id"],
            session_id,
        ):
            matching_player = player
            break

    if matching_player is None:
        send_reconnect_failed(
            client_socket,
            client_data,
            "The session token was not recognized.",
        )
        return

    player_id = matching_player["player_id"]

    # A connected player cannot be taken over by another connection.
    if matching_player["connected"]:
        send_reconnect_failed(
            client_socket,
            client_data,
            "This player is already connected.",
        )
        return

    # Verify that the player's reconnection window has not expired.
    deadline = matching_player["disconnect_deadline"]

    if deadline is None or time.monotonic() >= deadline:

        send_reconnect_failed(
            client_socket,
            client_data,
            "The reconnection window has expired.",
        )

        # Process the expired player immediately.
        check_reconnection_timeouts()
        return

    # Reuse the original player record instead of creating a new one.
    #
    # This is what preserves the player's game state.
    matching_player["socket"] = client_socket
    matching_player["address"] = client_data["address"]
    matching_player["input_buffer"] = client_data["input_buffer"]
    matching_player["output_buffer"] = client_data["output_buffer"]

    matching_player["connected"] = True
    matching_player["disconnect_deadline"] = None
    matching_player["close_after_write"] = False

    # Associate the new socket with the original player record.
    try:
        selector.modify(
            client_socket,
            selectors.EVENT_READ,
            matching_player,
        )

    except (KeyError, ValueError, OSError):
        matching_player["connected"] = False
        matching_player["socket"] = None
        matching_player["disconnect_deadline"] = (
            time.monotonic() + RECONNECT_TIMEOUT
        )

        return

    print(
        f"{matching_player['name']} (Player {player_id}) "
        "reconnected."
    )

    # Confirm the reconnection to the returning player.
    send_to_player(
        player_id,
        "RECONNECT_SUCCESS",
        {
            "message": "You have successfully reconnected.",
            "player_id": player_id,
            "session_id": matching_player["session_id"],
        },
    )

    # Notify the other player.
    opponent_id = 2 if player_id == 1 else 1

    if opponent_id in players:
        send_to_player(
            opponent_id,
            "OPPONENT_RECONNECTED",
            {
                "message": (
                    f"{matching_player['name']} has reconnected."
                ),
                "player_id": player_id,
            },
        )

    # Send the returning player the current game state.
    send_state_update()


def send_reconnect_failed(client_socket, client_data, reason):
    """Notify a client that reconnection was unsuccessful."""

    message = make_message(
        "RECONNECT_FAILED",
        payload={"message": reason},
    )

    queue_message(
        client_socket,
        client_data,
        message,
    )

    # Close this temporary connection after its response is sent.
    client_data["close_after_write"] = True


def check_reconnection_timeouts():
    """
    Check whether any disconnected player's grace period has expired.

    This function is called periodically by the server event loop.
    """

    now = time.monotonic()

    for player_id, player in list(players.items()):

        if player["connected"]:
            continue

        deadline = player["disconnect_deadline"]

        if deadline is None or now < deadline:
            continue

        print(
            f"Player {player_id} ({player['name']}) "
            "has exceeded the reconnection time limit."
        )

        opponent_id = 2 if player_id == 1 else 1
        opponent = players.get(opponent_id)

        # Remove the expired player's session.
        players.pop(player_id, None)

        if game_started and not game_over:

            if opponent is not None and opponent["connected"]:

                finish_game(
                    winner_id=opponent_id,
                    reason=(
                        "Your opponent did not reconnect "
                        "within 60 seconds. You win by forfeit."
                    ),
                )

            else:
                print(
                    "The game cannot continue because "
                    "both players are disconnected."
                )

        elif opponent is not None and opponent["connected"]:

            # If the game had not started, the remaining player
            # can wait for a new opponent.
            send_to_player(
                opponent_id,
                "LOBBY_WAIT",
                {
                    "message": (
                        "The other player's reconnection window "
                        "expired. Waiting for another player."
                    ),
                },
            )


# ---------------------------------------------------------------------
# Ship placement
# ---------------------------------------------------------------------

def handle_place_ships(player_id, message):
    """Validate and save a complete fleet placement."""

    player = players.get(player_id)

    if player is None or not player["connected"]:
        return

    if game_started:
        send_to_player(
            player_id,
            "ERROR",
            {"message": "Ship placement is already closed."},
        )
        return

    if player["ready"]:
        send_to_player(
            player_id,
            "ERROR",
            {"message": "Your fleet has already been accepted."},
        )
        return

    payload = message.get("payload", {})
    ship_list = payload.get("ships")

    valid, error_text, placements = validate_fleet(ship_list)

    if not valid:
        send_to_player(
            player_id,
            "ERROR",
            {"message": error_text},
        )
        return

    player["fleet"] = placements
    player["ready"] = True

    print(
        f"Player {player_id} ({player['name']}) "
        "has placed all five ships."
    )

    send_to_player(
        player_id,
        "STATE_UPDATE",
        {
            "stage": "waiting_for_opponent",
            "message": (
                "Your fleet has been accepted. "
                "Waiting for the other player."
            ),
            "session_id": player["session_id"],
        },
    )

    # Begin only after both players have connected and both fleets
    # have been accepted.
    if (
        len(players) == 2
        and all(
            player_data["connected"] and player_data["ready"]
            for player_data in players.values()
        )
    ):
        start_game()


def start_game():
    """Start the game after both players have valid fleets."""

    global game_started
    global active_player

    if len(players) != 2:
        return

    if not all(
        player["connected"] and player["ready"]
        for player in players.values()
    ):
        return

    game_started = True
    active_player = 1

    print("Both fleets accepted. The game is starting.")

    for player_id in players:
        send_to_player(
            player_id,
            "GAME_START",
            {
                "message": (
                    "Both fleets are ready. "
                    "The game has started."
                ),
                "active_player": active_player,
            },
        )

    send_state_update()


# ---------------------------------------------------------------------
# Turn and shot handling
# ---------------------------------------------------------------------

def handle_move(player_id, message):
    """Process one shot from the active player."""

    global active_player
    global last_move

    player = players.get(player_id)

    if player is None or not player["connected"]:
        return

    if not game_started or game_over:
        send_to_player(
            player_id,
            "ERROR",
            {
                "message": (
                    "The game is not currently accepting moves."
                )
            },
        )
        return

    # Pause gameplay if either player is disconnected.
    if not all(
        player_data["connected"]
        for player_data in players.values()
    ):
        send_to_player(
            player_id,
            "ERROR",
            {
                "message": (
                    "The game is paused while your opponent "
                    "is disconnected."
                )
            },
        )
        return

    if player_id != active_player:
        send_to_player(
            player_id,
            "ERROR",
            {"message": "It is not your turn."},
        )
        return

    opponent_id = 2 if player_id == 1 else 1
    opponent = players.get(opponent_id)

    if opponent is None:
        send_to_player(
            player_id,
            "ERROR",
            {"message": "Your opponent is no longer available."},
        )
        return

    payload = message.get("payload", {})
    row = payload.get("row")
    column = payload.get("col")

    # bool is a subclass of int in Python, so reject it explicitly.
    if (
        isinstance(row, bool)
        or isinstance(column, bool)
        or not isinstance(row, int)
        or not isinstance(column, int)
    ):
        send_to_player(
            player_id,
            "ERROR",
            {
                "message": (
                    "MOVE requires integer row and col values."
                )
            },
        )
        return

    if not (
        0 <= row < BOARD_SIZE
        and 0 <= column < BOARD_SIZE
    ):
        send_to_player(
            player_id,
            "ERROR",
            {"message": "That coordinate is outside the board."},
        )
        return

    target = (row, column)

    if target in player["shots"]:
        send_to_player(
            player_id,
            "ERROR",
            {
                "message": (
                    "You have already fired at that coordinate."
                )
            },
        )
        return

    player["shots"].add(target)

    opponent_ship_cells = set()

    for cells in opponent["fleet"].values():
        opponent_ship_cells.update(cells)

    if target in opponent_ship_cells:

        player["hits"].add(target)
        result = "HIT"

        print(
            f"Player {player_id} hit "
            f"{format_coordinate(row, column)}."
        )

    else:

        result = "MISS"

        print(
            f"Player {player_id} missed "
            f"{format_coordinate(row, column)}."
        )

    # Determine whether the shot sank a ship.
    sunk_ship = None

    if result == "HIT":

        for ship_name, cells in opponent["fleet"].items():

            if set(cells).issubset(player["hits"]):
                sunk_ship = ship_name
                break

    last_move = {
        "player_id": player_id,
        "coordinate": format_coordinate(row, column),
        "result": result,
        "sunk_ship": sunk_ship,
    }

    # Every valid shot changes the turn.
    active_player = opponent_id

    total_ship_cells = sum(FLEET.values())

    if len(player["hits"]) == total_ship_cells:

        finish_game(
            winner_id=player_id,
            reason="All opponent ships have been sunk.",
        )
        return

    send_state_update()


# ---------------------------------------------------------------------
# Game completion
# ---------------------------------------------------------------------

def finish_game(winner_id, reason):
    """Declare a winner and notify all connected players."""

    global game_over
    global active_player

    if game_over:
        return

    game_over = True
    active_player = None

    winner = players.get(winner_id)

    if winner is None:
        return

    print(
        f"Player {winner_id} ({winner['name']}) wins! "
        f"{reason}"
    )

    for player_id in list(players):

        send_to_player(
            player_id,
            "GAME_OVER",
            {
                "winner_id": winner_id,
                "winner_name": winner["name"],
                "reason": reason,
            },
        )


# ---------------------------------------------------------------------
# Disconnect handling
# ---------------------------------------------------------------------

def close_client(client_socket, notify_opponent=True):
    """
    Unregister and close a client socket.

    Unlike the original implementation, this function does not
    immediately remove a disconnected player from the game.

    Instead, it preserves the player's record and starts the
    reconnection timer.
    """

    try:
        selector_key = selector.get_key(client_socket)
        client_data = selector_key.data

    except (KeyError, ValueError, OSError):

        try:
            client_socket.close()
        except OSError:
            pass

        return

    try:
        selector.unregister(client_socket)

    except (KeyError, ValueError, OSError):
        pass

    try:
        client_socket.close()

    except OSError:
        pass

    if client_data is None:
        return

    player_id = client_data["player_id"]

    # This connection never registered as a player.
    if player_id is None:
        return

    player = players.get(player_id)

    # Make sure this is still the player's active socket.
    if player is not client_data:
        return

    # During server shutdown, simply close the connection.
    if not notify_opponent:

        player["connected"] = False
        player["socket"] = None
        player["disconnect_deadline"] = None
        return

    # Preserve the player's game information.
    player["connected"] = False
    player["socket"] = None

    # Start the 60-second reconnection window.
    player["disconnect_deadline"] = (
        time.monotonic() + RECONNECT_TIMEOUT
    )

    print(
        f"{player['name']} (Player {player_id}) disconnected."
    )

    opponent_id = 2 if player_id == 1 else 1
    opponent = players.get(opponent_id)

    if opponent is not None and opponent["connected"]:

        send_to_player(
            opponent_id,
            "OPPONENT_DISCONNECTED",
            {
                "message": (
                    f"{player['name']} disconnected. "
                    "Waiting up to 60 seconds for reconnection."
                ),
                "player_id": player_id,
                "timeout": RECONNECT_TIMEOUT,
            },
        )

    print(
        f"Player {player_id} has "
        f"{RECONNECT_TIMEOUT} seconds to reconnect."
    )


# ---------------------------------------------------------------------
# Incoming message handling
# ---------------------------------------------------------------------

def process_message(client_socket, client_data, message):
    """Validate and route an incoming protocol message."""

    is_valid, error_message = validate_client_message(message)

    if not is_valid:
        send_to_client_error(
            client_socket,
            client_data,
            error_message,
        )
        return

    msg_type = message.get("msg_type")
    player_id = client_data["player_id"]

    if msg_type == "CONNECT":

        handle_connect(
            client_socket,
            client_data,
            message,
        )

    elif msg_type == "RECONNECT":

        handle_reconnect(
            client_socket,
            client_data,
            message,
        )

    elif msg_type == "DISCONNECT":

        close_client(client_socket)
        return

    elif player_id is None:

        send_to_client_error(
            client_socket,
            client_data,
            "Send CONNECT or RECONNECT before game messages.",
        )

    elif msg_type == "PLACE_SHIPS":

        handle_place_ships(
            player_id,
            message,
        )

    elif msg_type == "MOVE":

        handle_move(
            player_id,
            message,
        )

    else:

        send_to_player(
            player_id,
            "ERROR",
            {
                "message": (
                    f"Message type {msg_type} is not valid here."
                )
            },
        )


def read_client(client_socket, client_data):
    """Receive and process incoming messages from a client."""

    try:
        received_data = client_socket.recv(4096)

    except BlockingIOError:
        return

    except OSError:
        close_client(client_socket)
        return

    # An empty read means the client disconnected.
    if not received_data:
        close_client(client_socket)
        return

    client_data["input_buffer"] += received_data

    # Process complete newline-delimited messages.
    while b"\n" in client_data["input_buffer"]:

        raw_message, client_data["input_buffer"] = (
            client_data["input_buffer"].split(b"\n", 1)
        )

        if not raw_message.strip():
            continue

        try:
            message = decode_message(raw_message)

        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            ValueError,
        ):
            send_to_client_error(
                client_socket,
                client_data,
                "Could not decode the message.",
            )
            continue

        process_message(
            client_socket,
            client_data,
            message,
        )

        # A RECONNECT message changes the selector's data from
        # the temporary connection record to the original player
        # record. Retrieve the current data after every message.
        try:
            selector_key = selector.get_key(client_socket)

        except (KeyError, ValueError, OSError):
            return

        client_data = selector_key.data

        if client_data["close_after_write"]:
            return


# ---------------------------------------------------------------------
# Outgoing message handling
# ---------------------------------------------------------------------

def write_client(client_socket, client_data):
    """Send buffered output when the socket is ready."""

    output_buffer = client_data["output_buffer"]

    if not output_buffer:
        return

    try:
        sent = client_socket.send(output_buffer)

    except BlockingIOError:
        return

    except OSError:
        close_client(client_socket)
        return

    client_data["output_buffer"] = output_buffer[sent:]

    if not client_data["output_buffer"]:

        if client_data["close_after_write"]:

            close_client(
                client_socket,
                notify_opponent=False,
            )
            return

        # No pending output remains; listen only for incoming data.
        try:
            selector.modify(
                client_socket,
                selectors.EVENT_READ,
                client_data,
            )

        except (KeyError, ValueError, OSError):
            close_client(client_socket)


# ---------------------------------------------------------------------
# Accept new connections
# ---------------------------------------------------------------------

def accept_connection(server_socket):
    """Accept a new TCP connection and register it with the selector."""

    try:
        client_socket, client_address = server_socket.accept()

    except BlockingIOError:
        return

    client_socket.setblocking(False)

    client_data = {
        "address": client_address,
        "socket": client_socket,

        "player_id": None,
        "name": None,

        "input_buffer": b"",
        "output_buffer": b"",

        "fleet": {},
        "shots": set(),
        "hits": set(),

        "ready": False,
        "connected": True,

        "session_id": None,
        "disconnect_deadline": None,

        "close_after_write": False,
    }

    selector.register(
        client_socket,
        selectors.EVENT_READ,
        client_data,
    )

    print(
        f"New connection from {client_address}."
    )


# ---------------------------------------------------------------------
# Main server loop
# ---------------------------------------------------------------------

def start_server(host, port):
    """Create the listening socket and run the selector event loop."""

    server_socket = socket.socket(
        socket.AF_INET,
        socket.SOCK_STREAM,
    )

    server_socket.setsockopt(
        socket.SOL_SOCKET,
        socket.SO_REUSEADDR,
        1,
    )

    server_socket.bind((host, port))
    server_socket.listen()
    server_socket.setblocking(False)

    selector.register(
        server_socket,
        selectors.EVENT_READ,
        data=None,
    )

    print(
        f"Battleship server listening on {host}:{port}"
    )
    print("Waiting for two players...")

    try:

        while True:

            # A timeout allows the server to check reconnection
            # deadlines even when no sockets have activity.
            events = selector.select(timeout=1.0)

            for key, mask in events:

                current_socket = key.fileobj

                # Handle new incoming connections.
                if current_socket is server_socket:

                    accept_connection(server_socket)
                    continue

                client_data = key.data

                if mask & selectors.EVENT_READ:

                    read_client(
                        current_socket,
                        client_data,
                    )

                # A read event may have closed or unregistered
                # the socket, so verify it is still registered.
                try:
                    selector.get_key(current_socket)

                except (KeyError, ValueError, OSError):
                    continue

                if mask & selectors.EVENT_WRITE:

                    # Retrieve the latest selector data. This matters
                    # when a RECONNECT message replaces the temporary
                    # connection record with the original player record.
                    current_data = selector.get_key(
                        current_socket
                    ).data

                    write_client(
                        current_socket,
                        current_data,
                    )

            # Check for expired reconnection windows.
            check_reconnection_timeouts()

    except KeyboardInterrupt:

        print("\nServer shutting down.")

    finally:

        # Close all client connections without starting new
        # reconnection timers during server shutdown.
        for selector_key in list(selector.get_map().values()):

            client_socket = selector_key.fileobj

            if client_socket is not server_socket:

                close_client(
                    client_socket,
                    notify_opponent=False,
                )

        try:
            selector.unregister(server_socket)

        except (KeyError, ValueError, OSError):
            pass

        selector.close()
        server_socket.close()


# ---------------------------------------------------------------------
# Command-line entry point
# ---------------------------------------------------------------------

def main():
    """Parse command-line arguments and start the server."""

    parser = argparse.ArgumentParser(
        description="Battleship game server."
    )

    parser.add_argument(
        "-i",
        "--hostname",
        default=HOST,
        help=(
            "IP address/interface to listen on "
            "(default: 0.0.0.0)."
        ),
    )

    parser.add_argument(
        "-p",
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Port to listen on (default: {DEFAULT_PORT}).",
    )

    args = parser.parse_args()

    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")

    start_server(
        args.hostname,
        args.port,
    )


if __name__ == "__main__":
    main()
