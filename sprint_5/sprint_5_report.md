# Demo Video

Of better quality:
[Watch the Sprint 5 Demonstration Video](https://drive.google.com/file/d/1A7kofU2dzGnlvBzAADx9mlx-Mz0uCDGN/view?usp=sharing)

I also have a version uploaded directly onto GitHub.

# Part A: Impairment & Stateful Reconnection Testing
- CML Link Condition Parameters
**Screenshot: active CML Link Condition properties on Gi0/3 (or client link) confirming 100ms–250ms latency, 20ms jitter, and 5–10% packet drop.**

  ![-](https://github.com/zlauer/CS-457-project/blob/main/sprint_5/screenshot%20of%20connected%20clients%20and%20link%20connection%20latency.png?raw=true)
  
- Wireshark Link Degradation Analysis
**Screenshot: TCP Retransmissions (tcp.analysis.retransmission).**

![-](https://github.com/zlauer/CS-457-project/blob/main/sprint_5/tcp.analysis.retransmission.png?raw=true)
  
**Screenshot: TCP Duplicate ACKs (tcp.analysis.duplicate_ack) and out-of-order delivery.**

![-](https://github.com/zlauer/CS-457-project/blob/main/sprint_5/tcp.analysis.duplicate_ack.png?raw=true)

**Screenshot: Timeouts and RTT delays during message exchanges.**

- Stateful Reconnection Console Logs
![-](https://github.com/zlauer/CS-457-project/blob/main/sprint_5/sprint5_stateful_reconnection.png?raw=true)
# Part B: Architectural Choices & Project Retrospective
# Part B: Architectural Choices & Project Retrospective

## Architectural Model Selection: Threads vs. Selectors

### Selected Concurrency Model

The Battleship server uses a single-threaded, event-driven concurrency model implemented with Python's `selectors` module.

This approach allows the server to monitor multiple client connections simultaneously without creating a separate operating system thread for each connected player. The server uses non-blocking TCP sockets and a centralized event loop to monitor incoming network activity.

When a client sends data, the selector identifies which socket is ready for reading, allowing the server to process incoming messages without waiting for activity from another client.

This architecture was selected because the Battleship application supports two players participating in a single game session. A selector-based design provides sufficient concurrency while minimizing resource consumption and synchronization complexity.

### Why Selectors Were Chosen Over Multithreading

Two primary concurrency approaches were considered:

- **Multithreading:** Assigning a separate thread to each connected client, allowing each connection to process independently.
- **Selectors:** Using a centralized event loop to monitor multiple sockets and process network events as they become available.

Although multithreading can simplify independent client handling, it introduces additional complexity when multiple threads need to access shared game state.

For this application, the selector-based approach was preferred because both players interact with the same game state. A centralized event loop makes it easier to coordinate player turns, validate incoming messages, manage disconnections, and maintain consistent game state.

### Evaluation of Concurrency Trade-offs

| Consideration | Multithreading | Selectors |
|---|---|---|
| Resource Overhead | Each thread requires memory and scheduling resources. | Uses a centralized event loop without creating a thread per client. |
| Context Switching | The operating system switches between active threads. | Avoids thread scheduling between client handlers. |
| Synchronization | May require mutex locks or thread-safe queues when accessing shared game state. | Processes game-state updates sequentially, reducing synchronization requirements. |
| State Isolation | Each client can have its own thread, but shared game data must still be coordinated. | Client-specific buffers and connection information are maintained centrally. |
| Scalability | Can support many clients, but thread management becomes increasingly complex. | Efficiently monitors multiple connections, although long-running operations can block the event loop. |
| Complexity | Requires thread lifecycle management and synchronization. | Requires event-loop management, non-blocking I/O, and message buffering. |

### Resource Management and Shared Game State

A major advantage of selectors is the reduced overhead associated with managing client connections.

In a multithreaded implementation, the server would create and manage separate threads for connected players. Each thread introduces additional memory usage and operating system scheduling overhead.

The selector-based implementation avoids this overhead by using a single event loop. Instead of waiting for one client to send data, the server monitors registered sockets and processes whichever connections are ready.

Multithreaded applications also frequently require synchronization primitives such as mutex locks to prevent multiple threads from modifying shared resources simultaneously.

For example, if two client threads attempted to update the game state at the same time, the server would need to coordinate access to player connection status, ship placements, turn ownership, board positions, and shot results.

The selector-based architecture reduces this concern because network events and game-state updates are processed sequentially through the main event loop. Consequently, mutex locks and thread-safe queues are unnecessary for ordinary game-state access in the current implementation.

### Scalability and Design Limitations

Although selectors provide efficient socket monitoring, they are not automatically suitable for every application.

The current implementation is designed around two players participating in a single Battleship session. This makes the selector-based model appropriate because the server does not need to manage hundreds of simultaneous connections or perform computationally intensive operations.

If the application were expanded to support multiple simultaneous games, the event-driven architecture could be extended to manage additional client connections and separate game sessions.

However, additional considerations would include:

- Managing separate game states for each session.
- Tracking client-to-game associations.
- Handling increased socket activity.
- Preventing long-running operations from blocking the event loop.
- Potentially introducing worker threads or processes for computationally expensive tasks.

For the current project requirements, selectors provide an appropriate balance between performance, maintainability, and implementation complexity.

---

## Library Choices & Rationale

The Battleship application relies on Python's standard library to implement network communication, command-line argument parsing, concurrency, protocol serialization, and application control.

Using standard library modules reduces external dependencies while providing the functionality necessary to implement the client-server architecture.

### Python Standard Library Overview

| Library | Application | Purpose and Rationale |
|---|---|---|
| `socket` | Client and Server | Provides TCP socket creation, connection management, binding, listening, sending, and receiving. Establishes the underlying network communication between clients and the server. |
| `argparse` | Client and Server | Parses command-line arguments, including the server hostname, destination port, and listening port. Also provides automatic usage instructions and argument validation. |
| `selectors` | Server | Implements event-driven I/O by monitoring multiple client sockets. Allows the server to respond to incoming network activity without creating a separate thread for each client. |
| `json` | Client and Server | Serializes and deserializes messages exchanged through the custom application protocol. Provides a structured format for commands, player information, ship placements, and game updates. |
| `sys` | Client and Server | Provides access to application termination and exit status codes. Supports graceful exits when unrecoverable errors occur. |

### Library Functionality and Integration

**`socket` — Network Communication**

The `socket` module provides the foundation of the client-server architecture.

The server creates a TCP listening socket, binds it to `0.0.0.0` and the configured port, and waits for incoming client connections.

The client uses a TCP socket to connect to the server using the supplied hostname and port.

The module also provides error handling for network-related problems, including connection failures and DNS resolution errors.

TCP was selected because reliable, ordered byte-stream communication is important for exchanging game commands and maintaining consistent game state.

**`argparse` — Command-Line Configuration**

The `argparse` module provides a consistent interface for launching both the server and clients.

The server accepts a listening port, while the client accepts a hostname and destination port.

This allows the application to operate in different network environments without requiring hardcoded IP addresses or port numbers.

It also provides automatic help messages through the `-h` argument.

**`selectors` — Concurrent Client Management**

The `selectors` module provides the server's event-driven concurrency model.

Rather than blocking while waiting for one particular client, the server registers connected sockets with a selector and monitors them for incoming data.

When a socket becomes ready, the server processes the corresponding event.

This supports simultaneous participation by both Battleship players while maintaining centralized game-state management.

**`json` — Custom Application Protocol**

The `json` module provides structured message serialization and deserialization.

The application uses newline-delimited JSON messages, allowing both clients and the server to exchange structured commands.

Examples of information communicated through the protocol include:

- Player connection requests.
- Lobby waiting notifications.
- Ship placement submissions.
- Shot coordinates.
- Shot validation results.
- Game-state updates.
- Player disconnection and reconnection events.

Because TCP provides a byte stream rather than individual message boundaries, the application uses newline delimiters and input buffering to identify complete messages before attempting JSON deserialization.

**`sys` — Application Control and Error Handling**

The `sys` module supports application-level control and graceful termination.

It allows the application to exit with appropriate status codes when unrecoverable errors occur.

For example, a client that cannot resolve the specified server hostname should display a helpful error message and terminate rather than attempting to establish a connection using an invalid address.

### Overall Library Integration

These libraries work together to implement the Battleship application's communication architecture.

The general communication workflow is:

1. `argparse` processes the server or client command-line arguments.
2. `socket` establishes the underlying TCP connection.
3. `selectors` monitors client connections on the server.
4. `json` converts application messages between Python objects and serialized network data.
5. `sys` supports application termination and error handling.

Together, these modules provide the functionality needed to implement the custom Battleship protocol without requiring third-party networking frameworks.

### Summary

The combination of Python's standard library and an event-driven concurrency model provides a lightweight and maintainable architecture for the Battleship application.

The decision to use `selectors` instead of multithreading was based primarily on the application's limited number of simultaneous players, shared game-state requirements, and the desire to minimize synchronization complexity.

This design allows the server to manage multiple TCP connections while maintaining centralized control over game logic, protocol validation, and player interactions.

# Project Retrospective
- **What went well:**
- **What Could Be Improved:**
