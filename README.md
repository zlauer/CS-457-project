# Battleship: Networked Client-Server Game

## Project Overview

This project implements a two-player Battleship game using Python TCP sockets. It follows a client-server architecture in which a central server manages the game state, validates player actions, and coordinates communication between two clients.

The project was developed to demonstrate practical networking concepts, including TCP communication, DNS resolution, DHCP configuration, application-layer protocols, socket programming, and network troubleshooting using Cisco Modeling Lab (CML) and Wireshark.

Players connect to the server, place their ships, and take turns attacking their opponent's board. The server is authoritative: it validates actions and maintains the official game state.

## Features

- **Two-player gameplay:** Supports two clients connected to one central server.
- **TCP socket communication:** Uses reliable TCP connections for client-server messaging.
- **Custom application protocol:** Exchanges newline-delimited JSON messages.
- **DNS resolution:** Clients resolve the server hostname before establishing a connection.
- **Server-side game management:** The server validates ship placement, moves, turns, and game outcomes.
- **Player-selected ship placement:** Each player submits their complete fleet before the game begins.
- **Disconnect handling:** Detects disconnected clients and provides a reconnection window.
- **Session-based reconnection:** Uses session tokens to allow players to reconnect to an existing game.
- **Network testing:** Supports testing through Cisco Modeling Lab and packet analysis with Wireshark.

## Technologies and Libraries

| Technology | Purpose |
|---|---|
| Python 3 | Primary programming language |
| `socket` | TCP client-server communication |
| `selectors` | Event-driven server I/O management |
| `argparse` | Command-line argument parsing |
| `json` | Message serialization and deserialization |
| `time` | Timestamps and reconnection timeout tracking |
| `secrets` | Generation of session tokens |
| `Wireshark` | Packet capture and network analysis |
| `Cisco Modeling Lab` | Network topology and connectivity testing |

## Project Architecture

The project uses a client-server model.

- **Server:** Listens for incoming TCP connections, manages connected players, validates messages, and maintains the authoritative game state.
- **Client:** Connects to the server, collects player input, sends game actions, and displays server responses.
- **Protocol:** Defines the message format and message types exchanged between clients and the server.
- **Network environment:** Cisco Modeling Lab provides the network topology used to test connectivity, DNS, DHCP, and network impairments.

The server uses Python's `selectors` module to manage multiple client connections through a single event loop rather than creating a separate thread for each client.

### Communication Flow

1. A client resolves the server hostname through DNS.
2. The client establishes a TCP connection to the server.
3. The client sends a `CONNECT` message containing its player name.
4. The server assigns the player an ID and waits for the second player.
5. Both players submit their ship placements.
6. The server validates both fleets and starts the game.
7. Players exchange moves through the server.
8. The server updates the game state and sends each player the appropriate information.
9. The game ends when a player wins or the opponent forfeits.

## Battleship Rules

The game uses a standard 10 × 10 Battleship board.

Each player places the following five ships:

| Ship | Length |
|---|---:|
| Carrier | 5 |
| Battleship | 4 |
| Cruiser | 3 |
| Submarine | 3 |
| Destroyer | 2 |

Players select a starting coordinate and orientation for each ship.

- Board columns: A–J
- Board rows: 1–10
- Orientations: Horizontal (`H`) or Vertical (`V`)
- Ships cannot overlap.
- Ships must remain within the board boundaries.
- Players take turns attacking their opponent's board.

The first player to sink all five of their opponent's ships wins.

## Project Structure

The repository is organized into source code, tests, and project documentation.

```text
CS-457-project/
│
├── source/
│   ├── server.py
│   ├── client.py
│   ├── protocol.py
│   └── test_protocol.py
│
├── docs/
│   ├── protocol_blueprint.md
│   ├── fsm_specification.md
│   └── ...
│
├── ai_prompt.md
└── README.md
```

Additional deliverables, packet captures, screenshots, and sprint documentation may be included in their respective folders.

## Installation and Requirements

### Requirements

- Python 3.10 or newer recommended
- Two client terminals
