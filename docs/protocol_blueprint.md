# Battleship Application Protocol

## 1. Protocol Overview

The Battleship application uses a custom application-layer protocol implemented over TCP sockets. The protocol allows two clients to communicate with a centralized game server to establish connections, register players, submit ship placements, exchange moves, and receive game-state updates.

Messages are exchanged using **newline-delimited JSON (NDJSON)**. Each message is serialized into JSON, encoded as UTF-8, and terminated with a newline character (`\n`). This provides message boundaries over TCP's continuous byte stream.

The protocol was designed to support the following application requirements:

- Two-player client-server communication.
- Player registration and identification.
- Manual placement and validation of all five Battleship ships.
- Turn-based gameplay and shot validation.
- Communication of hits, misses, and game outcomes.
- Graceful handling of client disconnections.
- Session-based reconnection and preservation of game state.
- Structured error reporting and message validation.

The protocol implementation is shared between the client and server through `protocol.py`, which provides message creation, encoding, decoding, validation, coordinate conversion, and fleet validation.

## 2. Standard Message Structure

Every protocol message follows a standardized JSON structure containing four primary fields.

```json
{
    "msg_type": "MESSAGE_TYPE",
    "player_id": null,
    "payload": {},
    "timestamp": 1727000000.0
}
```

| Field | Data Type | Description |
|---|---|---|
| `msg_type` | String | Identifies the type of protocol message being exchanged. |
| `player_id` | Integer or null | Identifies the player associated with the message. The server assigns player IDs. |
| `payload` | Object | Contains message-specific information, such as player names, coordinates, ship placements, or game-state information. |
| `timestamp` | Number | Records the time the message was created using Python's `time.time()` function. |

The `make_message()` function in `protocol.py` creates messages using this standardized structure.

Player IDs are assigned by the server:
- Player 1 receives ID `1`.
- Player 2 receives ID `2`.
- Unregistered connections use `null`.

The payload is a JSON object and may contain different fields depending on the message type.

## 3. Message Framing and TCP Communication

The application uses TCP for reliable, ordered communication between clients and the server.

However, TCP provides a continuous stream of bytes rather than preserving individual application messages. Therefore, the application implements its own message-framing mechanism using newline delimiters.

### 3.1 Message Encoding

The `encode_message()` function converts a Python dictionary into JSON, appends a newline character, and encodes the result into UTF-8 bytes.

```python
def encode_message(message):
    return (json.dumps(message) + "\n").encode("utf-8")
```

### 3.2 Message Decoding

The `decode_message()` function converts received JSON data into a Python dictionary.

It verifies that:
- The received data contains valid JSON.
- The decoded message is a JSON object.
- The message contains a recognized message type.
- The payload is a JSON object.

### 3.3 TCP Buffering

Because TCP does not guarantee that an entire message will arrive in one network read, the server maintains an input buffer for each client connection.

The server appends incoming data to the client's buffer and processes messages only when a complete newline-delimited message has been received.

This approach handles two important situations:

1. **Partial messages:** A message may arrive across multiple socket reads. The server retains incomplete data until the remaining bytes arrive.
2. **Multiple messages:** Multiple messages may arrive in one socket read. The server separates and processes each complete message individually.

The server also maintains output buffers for outgoing messages. This allows it to handle situations where a socket cannot immediately transmit all queued data.

These buffering mechanisms prevent incomplete or combined TCP reads from being incorrectly interpreted as individual application messages.

## 4. Client-to-Server Messages

The following message types are permitted to originate from clients.

The `CLIENT_MESSAGE_TYPES` collection in `protocol.py` defines the accepted client message types.

### 4.1 CONNECT

**Direction:** Client → Server

**Purpose:** Requests a new connection to the Battleship game and registers the player's name.

Payload:

```json
{
    "player_name": "Player1"
}
```

Example:

```json
{
    "msg_type": "CONNECT",
    "player_id": null,
    "payload": {
        "player_name": "Player1"
    },
    "timestamp": 1727000000.0
}
```

The server validates the player name, assigns an available player ID, and creates a player record.

Player names are stripped of surrounding whitespace and limited to 20 characters. If no usable name is provided, the server uses the default name `Player`.

If only one player has connected, the server responds with `LOBBY_WAIT`.

If both player slots are occupied, or the game has already started or ended, the server rejects the connection with an `ERROR` message.

### 4.2 RECONNECT

**Direction:** Client → Server

**Purpose:** Requests restoration of a previously disconnected player session.

Payload:

```json
{
    "session_id": "SERVER_GENERATED_SESSION_TOKEN"
}
```

Example:

```json
{
    "msg_type": "RECONNECT",
    "player_id": null,
    "payload": {
        "session_id": "SERVER_GENERATED_SESSION_TOKEN"
    },
    "timestamp": 1727000000.0
}
```

The session token is originally generated by the server when the player connects.

The client saves this token and uses it if the connection is unexpectedly interrupted.

The server validates the token and checks whether the original player session is still eligible for reconnection.

A successful request results in `RECONNECT_SUCCESS`, followed by a `STATE_UPDATE` containing the restored player's current game state.

An unsuccessful request results in `RECONNECT_FAILED`.

### 4.3 PLACE_SHIPS

**Direction:** Client → Server

**Purpose:** Submits the player's complete fleet placement.

Payload:

```json
{
    "ships": [
        {
            "name": "Carrier",
            "start": "A1",
            "orientation": "H"
        },
        {
            "name": "Battleship",
            "start": "C3",
            "orientation": "V"
        },
        {
            "name": "Cruiser",
            "start": "F2",
            "orientation": "H"
        },
        {
            "name": "Submarine",
            "start": "A5",
            "orientation": "V"
        },
        {
            "name": "Destroyer",
            "start": "H8",
            "orientation": "H"
        }
    ]
}
```

The player submits all five ships in a single message rather than sending separate messages for each ship.

The fleet consists of:

| Ship | Length |
|---|---:|
| Carrier | 5 |
| Battleship | 4 |
| Cruiser | 3 |
| Submarine | 3 |
| Destroyer | 2 |

Each ship contains:
- `name`: The ship's assigned name.
- `start`: Its starting coordinate on the board.
- `orientation`: Its placement direction (`H` for horizontal or `V` for vertical).

The server uses `validate_fleet()` to verify the submitted fleet.

Validation includes:
- All five required ships are present.
- No ship is duplicated.
- Ship names are recognized.
- Starting coordinates are valid.
- Orientations are valid.
- Ships remain within the 10×10 board.
- Ships do not overlap.

If the fleet is valid, the server saves the placement and marks the player as ready.

If the fleet is invalid, the server responds with an `ERROR` message explaining the problem.

The game begins only after both players have connected and submitted valid fleets.

### 4.4 MOVE

**Direction:** Client → Server

**Purpose:** Submits a shot against the opponent's Battleship board.

Payload:

```json
{
    "row": 2,
    "col": 4
}
```

Example:

```json
{
    "msg_type": "MOVE",
    "player_id": 1,
    "payload": {
        "row": 2,
        "col": 4
    },
    "timestamp": 1727000000.0
}
```

Coordinates use zero-based indexing internally.

The board contains 10 rows and 10 columns:

- Valid row values: `0–9`.
- Valid column values: `0–9`.

The client converts human-readable coordinates into numeric row and column values before submitting a move.

The server validates that:
- Both coordinates are integers.
- The coordinates are within the board.
- The game is active.
- The requesting player owns the current turn.
- The player has not already fired at that coordinate.
- Both players are connected.

After validation, the server determines whether the shot is a hit or miss and updates the game state.

A valid move results in updated game-state information being sent to both players.

### 4.5 DISCONNECT

**Direction:** Client → Server

**Purpose:** Notifies the server that a client is intentionally leaving the application.

Payload:

```json
{}
```

Example:

```json
{
    "msg_type": "DISCONNECT",
    "player_id": 1,
    "payload": {},
    "timestamp": 1727000000.0
}
```

The server unregisters and closes the associated socket.

The player's game information is preserved when the disconnection is handled as a normal player disconnection, allowing the player to attempt reconnection during the configured grace period.

The server notifies the remaining connected opponent using `OPPONENT_DISCONNECTED`.

## 5. Server-to-Client Messages

The server sends messages to communicate connection status, game progress, errors, and game outcomes.

### 5.1 LOBBY_WAIT

**Direction:** Server → Client

**Purpose:** Notifies the first connected player that the server is waiting for another player.

Payload:

```json
{
    "message": "Waiting for another player.",
    "session_id": "SERVER_GENERATED_SESSION_TOKEN"
}
```

Example:

```json
{
    "msg_type": "LOBBY_WAIT",
    "player_id": 1,
    "payload": {
        "message": "Waiting for another player.",
        "session_id": "SERVER_GENERATED_SESSION_TOKEN"
    },
    "timestamp": 1727000000.0
}
```

The response provides the player with their assigned ID and a session token.

The client saves the session token so that it can be used if the connection is interrupted.

### 5.2 CONNECT_SUCCESS

**Direction:** Server → Client (reserved)

**Purpose:** Intended to represent a successful initial connection.

`CONNECT_SUCCESS` is included in the recognized `MESSAGE_TYPES` collection and is accepted by the client as a possible response.

However, the current server implementation uses `LOBBY_WAIT` or `STATE_UPDATE` to communicate successful registration instead of explicitly sending `CONNECT_SUCCESS`.

It is therefore a recognized but currently unused message type.

### 5.3 GAME_START

**Direction:** Server → Client

**Purpose:** Announces that both players have submitted valid fleets and the game is beginning.

Payload:

```json
{
    "message": "Both fleets are ready. The game has started.",
    "active_player": 1
}
```

Example:

```json
{
    "msg_type": "GAME_START",
    "player_id": 1,
    "payload": {
        "message": "Both fleets are ready. The game has started.",
        "active_player": 1
    },
    "timestamp": 1727000000.0
}
```

The server selects Player 1 as the initial active player.

A `STATE_UPDATE` is also sent after the game begins.

### 5.4 STATE_UPDATE

**Direction:** Server → Client

**Purpose:** Provides a player with their current game state.

This is one of the most important messages in the application because it allows the clients to display the current game without independently maintaining authoritative game information.

Example:

```json
{
    "msg_type": "STATE_UPDATE",
    "player_id": 1,
    "payload": {
        "stage": "playing",
        "active_player": 1,
        "your_board": {
            "ships": [
                [0, 0],
                [0, 1]
            ],
            "hits": [],
            "misses": []
        },
        "opponent_board": {
            "hits": [],
            "misses": []
        },
        "last_move": null,
        "session_id": "SERVER_GENERATED_SESSION_TOKEN",
        "opponent_name": "Player2"
    },
    "timestamp": 1727000000.0
}
```

The example board coordinates are abbreviated for readability.

The payload contains the following fields:

| Field | Description |
|---|---|
| `stage` | Identifies the current game stage. |
| `active_player` | Identifies which player is allowed to make the next move. |
| `your_board` | Contains the player's own ship positions, incoming hits, and incoming misses. |
| `opponent_board` | Contains the player's recorded hits and misses against the opponent. |
| `last_move` | Contains information about the most recent valid shot. |
| `session_id` | Provides the player's session token for reconnection. |
| `opponent_name` | Identifies the other player's name, or `null` if no opponent is registered. |

The `stage` field can contain the following values:

| Stage | Description |
|---|---|
| `waiting_for_players` | The server is waiting for another player to connect. |
| `placing_ships` | Both players are connected and fleet placement is underway. |
| `waiting_for_opponent` | The player's fleet has been accepted, but the opponent has not completed placement. |
| `playing` | Both fleets have been accepted and gameplay is active. |
| `game_over` | The game has ended. |

The `last_move` field identifies the most recent valid shot and contains:

- `player_id`: The player who fired.
- `coordinate`: The human-readable coordinate.
- `result`: Either `HIT` or `MISS`.
- `sunk_ship`: The name of a sunk ship, or `null` if no ship was sunk.

State updates are personalized for each player. The server does not reveal the opponent's unhit ship locations.

### 5.5 RECONNECT_SUCCESS

**Direction:** Server → Client

**Purpose:** Confirms that a disconnected player has successfully restored their previous session.

Payload:

```json
{
    "message": "You have successfully reconnected.",
    "player_id": 1,
    "session_id": "SERVER_GENERATED_SESSION_TOKEN"
}
```

Example:

```json
{
    "msg_type": "RECONNECT_SUCCESS",
    "player_id": 1,
    "payload": {
        "message": "You have successfully reconnected.",
        "player_id": 1,
        "session_id": "SERVER_GENERATED_SESSION_TOKEN"
    },
    "timestamp": 1727000000.0
}
```

The server reuses the original player record rather than creating a new player.

This preserves:
- Player ID and name.
- Ship placements.
- Previous shots.
- Successful hits.
- Fleet readiness.
- Existing game progress.

After successful reconnection, the server sends a `STATE_UPDATE` so the returning client can restore its display.

### 5.6 RECONNECT_FAILED

**Direction:** Server → Client

**Purpose:** Notifies a client that its reconnection request could not be completed.

Payload:

```json
{
    "message": "The reconnection window has expired."
}
```

Example:

```json
{
    "msg_type": "RECONNECT_FAILED",
    "player_id": null,
    "payload": {
        "message": "The reconnection window has expired."
    },
    "timestamp": 1727000000.0
}
```

Possible failure conditions include:
- The session token is not recognized.
- The player is already connected.
- The reconnection window has expired.
- The session is otherwise unavailable.

The server closes the temporary connection after sending the failure response.

### 5.7 OPPONENT_DISCONNECTED

**Direction:** Server → Connected Opponent

**Purpose:** Notifies the remaining player that their opponent has disconnected.

Payload:

```json
{
    "message": "Player2 disconnected. Waiting up to 60 seconds for reconnection.",
    "player_id": 2,
    "timeout": 60
}
```

Example:

```json
{
    "msg_type": "OPPONENT_DISCONNECTED",
    "player_id": 1,
    "payload": {
        "message": "Player2 disconnected. Waiting up to 60 seconds for reconnection.",
        "player_id": 2,
        "timeout": 60
    },
    "timestamp": 1727000000.0
}
```

The game is temporarily paused while a player is disconnected.

The remaining player is notified that the disconnected opponent has a limited amount of time to return.

### 5.8 OPPONENT_RECONNECTED

**Direction:** Server → Connected Opponent

**Purpose:** Notifies the remaining player that their opponent has successfully reconnected.

Payload:

```json
{
    "message": "Player2 has reconnected.",
    "player_id": 2
}
```

Example:

```json
{
    "msg_type": "OPPONENT_RECONNECTED",
    "player_id": 1,
    "payload": {
        "message": "Player2 has reconnected.",
        "player_id": 2
    },
    "timestamp": 1727000000.0
}
```

Once the disconnected player successfully reconnects, the server restores their original player record and notifies the opponent.

The game can then continue using the preserved game state.

### 5.9 ERROR

**Direction:** Server → Client

**Purpose:** Reports invalid requests, rejected game actions, and other application-level errors.

Payload:

```json
{
    "message": "It is not your turn."
}
```

Example:

```json
{
    "msg_type": "ERROR",
    "player_id": 1,
    "payload": {
        "message": "It is not your turn."
    },
    "timestamp": 1727000000.0
}
```

Possible errors include:
- Invalid message structure.
- Unsupported client message types.
- Invalid ship placement.
- Invalid coordinates.
- Attempting to fire outside the player's turn.
- Attempting to fire at an already-used coordinate.
- Attempting to submit moves before the game starts.
- Attempting to connect when the game is unavailable.

The server uses `validate_client_message()` and application-specific validation functions to reject invalid messages and actions.

### 5.10 GAME_OVER

**Direction:** Server → Client

**Purpose:** Announces the conclusion of the game and identifies the winner.

Payload:

```json
{
    "winner_id": 1,
    "winner_name": "Player1",
    "reason": "All opponent ships have been sunk."
}
```

Example:

```json
{
    "msg_type": "GAME_OVER",
    "player_id": 1,
    "payload": {
        "winner_id": 1,
        "winner_name": "Player1",
        "reason": "All opponent ships have been sunk."
    },
    "timestamp": 1727000000.0
}
```

The server sends this message to both players when the game ends.

Possible
