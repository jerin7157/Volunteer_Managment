# Volunteer Management System

A real-time, QR-powered orchestration platform for managing volunteers and guests at events or organizations. This system streamlines the process of linking volunteers to physical ID cards, tracking their availability, and assigning them to arriving guests using QR code verification.

## 🚀 Key Features

- **Real-Time Orchestration**: Powered by **Flask-SocketIO**, updates to volunteer and guest statuses are broadcasted instantly across all connected terminals.
- **QR ID Card Integration**:
  - Securely link physical QR codes to volunteer profiles.
  - Quick-scan assignment: Assign volunteers to guests by scanning their ID card.
  - Camera-verified unlinking to prevent unauthorized changes.
- **Volunteer Management**:
  - Manual registration and bulk CSV uploads.
  - Instant status tracking (Free/Busy).
  - Search and filter by name, ID, or Registration Number.
- **Guest Registry**:
  - Track guest arrival times and assignment history.
  - Automated ID generation (e.g., G-101, G-102).
  - Bulk guest data import via CSV.
- **Admin Dashboard**:
  - Master control for user management.
  - Secure ID generation: Bulk export QR codes as high-quality PNGs in a ZIP archive.
- **Volunteer Portal**:
  - Dedicated interface (`/volunteer`) for on-the-ground guest assignments.
  - Built-in QR scanner for mobile-first orchestration.
  - Quick-register guests who are not yet in the registry.
- **Security & Access Control**:
  - Role-based access (Admin vs. Volunteer).
  - Protected API endpoints and password hashing via `werkzeug.security`.
  - Single-device login enforcement for volunteers.

## 📱 User Portals

### 🛠️ Admin Dashboard (`/`)
Ideal for laptops and desktop use, providing a high-level overview of the entire system.
- **Volunteer Management**: Register, bulk upload, and search volunteers.
- **Guest Registry**: Monitor arrivals and handle bulk exports.
- **Admin Control**: Reset passwords and manage system users.
- **QR Export**: Generate batches of QR codes for physical ID cards.

### ⚡ Volunteer Portal (`/volunteer`)
Designed specifically for **mobile-first** edge usage by coordinators or volunteers at the event entrance.
- **Quick Guest Search**: Filter waiting guests by name or ID.
- **QR-Powered Assignment**: Instantly link a volunteer to a guest by scanning their physical ID card.
- **Real-Time Notifications**: Instant feedback via Socket.io when assignments are confirmed.
- **On-the-Fly Registration**: Quick-register new guests who aren't in the system without switching views.

## 🛠️ Tech Stack

- **Backend**: Python (Flask, Flask-SocketIO)
- **Database**: MySQL (with connection pooling)
- **Frontend**: Glassmorphic UI with CSS & Vanilla JS
- **Tools**: `qrcode`, `python-dotenv`, `mysql-connector-python`

## ⚙️ Getting Started

### Prerequisites

- **Python 3.8+**
- **MySQL Server** (Ensure it's running locally or accessible via network)

### Installation

1. **Clone the repository**:
   ```bash
   git clone https://github.com/jerin7157/Volunteer_Managment.git
   cd S_project
   ```
2. **Create a virtual environment** (recommended):
   ```bash
   python -m venv venv
   # On Windows:
   .\venv\Scripts\activate
   # On macOS/Linux:
   source venv/bin/activate
   ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

### Configuration

Create a `.env` file in the root directory with the following variables:

```env
DB_HOST=localhost
DB_USER=root
DB_PASSWORD=your_mysql_password
DB_NAME=volunteer_db
SECRET_KEY=your_secret_key_here
```

### Database Initialization

The system is designed to be plug-and-play. On the first run, it will:
1. Create the database (`DB_NAME`) if it doesn't exist.
2. Initialize all necessary tables (`volunteers`, `guests`, `users`).
3. Seed a default **Admin** account:
   - **Username**: `admin`
   - **Password**: `admin` (Please change this immediately upon first login!)

---

## 📊 CSV Format Specification

For bulk uploads, ensure your CSV files follow these exact header formats (case-sensitive):

### Volunteers (`Reg_no, Name, Class, Phone, Email`)
| Reg_no | Name | Class | Phone | Email |
| :--- | :--- | :--- | :--- | :--- |
| V123 | John Doe | 10-A | 9876543210 | john@example.com |

### Guests (`Name, Company, Designation, Phone, Email`)
| Name | Company | Designation | Phone | Email |
| :--- | :--- | :--- | :--- | :--- |
| Jane Smith | Google | Engineer | 9988776655 | jane@google.com |

---

## 🏃 Running the Application

### 1. Start the Server
Run the Flask application from your terminal:
```bash
python Project.py
```
By default, the server runs on `http://localhost:5000`, allowing access from any device on your local network.

### 📋 Quick User Guide
- **Login**: Use the seeded `admin` credentials to log in.
- **Admin Control**: Access the main dashboard at `/` for configuration and management.
- **Field Assignment**: Direct your event coordinators to the `/volunteer` portal on their mobile devices to begin assigning volunteers to guests.

### 2. Access from Other Devices
To access the system from a mobile phone or another computer:

#### Find Your Local IP Address
Open a **new** terminal window and run:
- **Windows**: `ipconfig` (Look for `IPv4 Address` under your active Wi-Fi/Ethernet adapter, e.g., `192.168.1.5`)
- **Linux/macOS**: `ifconfig` or `ip addr show` (Look for `inet 192.168.x.x`)

#### Connect
On your other device, open the browser and enter:
- **Admin Portal**: `http://<YOUR_IP_ADDRESS>:5000`
- **Volunteer Portal**: `http://<YOUR_IP_ADDRESS>:5000/volunteer`

> [!TIP]
> Ensure both your computer and the other device are connected to the **same Wi-Fi network**. If you can't connect, check if your **Windows Firewall** is blocking port `5000`.

### 3. Camera Access (Important)
Modern browsers disable camera access (for the QR scanner) over insecure `http` connections. 

- **Local Host**: Access via `http://localhost:5000` (Camera works by default).
- **Other Devices (Chrome/Edge)**:
  1. Open Chrome/Edge on your device.
  2. Go to `chrome://flags/#unsafely-treat-insecure-origin-as-secure`.
  3. **Enable** the flag.
  4. Paste your server's IP (e.g., `http://192.168.1.5:5000`) into the text box.
  5. Restart the browser.
- **Production/Remote**: Serve over `https` using a tool like **ngrok** or a proper SSL certificate.

## 📂 Project Structure

- `Project.py`: Core Flask application and SocketIO logic.
- `static/`: CSS and Client-side JS assets.
- `templates/`: HTML structures (Admin and Volunteer portals).
- `uploads/`: Temporary storage for file processing.

## 📄 License

This project is licensed under the [MIT License](LICENSE).
