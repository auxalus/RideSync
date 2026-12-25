-- =============================================================================
-- RideSync (IMCC & Pune Campus Two-Wheeler Pooling Platform)
-- MySQL 8.4 Database Schema (DDL) & Core Application Queries (DML / DQL)
-- Database: ridesync_db (127.0.0.1:3306)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. SCHEMA CREATION QUERIES (DDL) — generated via `manage.py sqlmigrate`
-- -----------------------------------------------------------------------------

-- 1.1 Student User & OTP Verification (accounts app)
CREATE TABLE `accounts_studentuser` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `password` varchar(128) NOT NULL,
  `last_login` datetime(6) NULL,
  `is_superuser` bool NOT NULL,
  `username` varchar(150) NOT NULL UNIQUE,
  `first_name` varchar(150) NOT NULL,
  `last_name` varchar(150) NOT NULL,
  `email` varchar(254) NOT NULL,
  `is_staff` bool NOT NULL,
  `is_active` bool NOT NULL,
  `date_joined` datetime(6) NOT NULL,
  `phone` varchar(20) NOT NULL,
  `gender` varchar(20) NOT NULL,
  `campus` varchar(120) NOT NULL,
  `student_id_number` varchar(40) NOT NULL,
  `college_email_verified` bool NOT NULL,
  `mobile_verified` bool NOT NULL,
  `verification_status` varchar(20) NOT NULL,
  `preferred_role` varchar(10) NOT NULL,
  `rating_avg` numeric(3, 2) NOT NULL,
  `total_pools` integer UNSIGNED NOT NULL CHECK (`total_pools` >= 0),
  `green_streak_days` integer UNSIGNED NOT NULL CHECK (`green_streak_days` >= 0),
  `co2_saved_kg` numeric(6, 2) NOT NULL,
  `sos_contact_name` varchar(100) NOT NULL,
  `sos_contact_phone` varchar(20) NOT NULL
);

CREATE TABLE `accounts_otpverification` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `channel` varchar(20) NOT NULL,
  `target` varchar(150) NOT NULL,
  `code` varchar(6) NOT NULL,
  `is_verified` bool NOT NULL,
  `created_at` datetime(6) NOT NULL,
  `expires_at` datetime(6) NOT NULL
);

-- 1.2 Vehicles, Ride Pools, Bookings & Feedback (rides app)
CREATE TABLE `rides_vehicle` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `make_model` varchar(120) NOT NULL,
  `vehicle_type` varchar(40) NOT NULL,
  `plate_number` varchar(32) NOT NULL,
  `license_number` varchar(40) NOT NULL,
  `license_expiry` date NULL,
  `vehicle_photo` varchar(100) NULL,
  `license_photo` varchar(100) NULL,
  `rc_document` varchar(100) NULL,
  `spare_helmet_verified` bool NOT NULL,
  `hairnet_stocked` bool NOT NULL,
  `verification_status` varchar(20) NOT NULL,
  `is_primary` bool NOT NULL,
  `created_at` datetime(6) NOT NULL,
  `updated_at` datetime(6) NOT NULL,
  `owner_id` bigint NOT NULL,
  CONSTRAINT `rides_vehicle_owner_id_a272699d_fk_accounts_studentuser_id`
    FOREIGN KEY (`owner_id`) REFERENCES `accounts_studentuser` (`id`)
);

CREATE TABLE `rides_ridepool` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `origin` varchar(160) NOT NULL,
  `destination` varchar(160) NOT NULL,
  `corridor_via` varchar(160) NOT NULL,
  `departure_time` datetime(6) NOT NULL,
  `pickup_eta_minutes` integer UNSIGNED NOT NULL CHECK (`pickup_eta_minutes` >= 0),
  `trip_duration_minutes` integer UNSIGNED NOT NULL CHECK (`trip_duration_minutes` >= 0),
  `distance_km` numeric(5, 1) NOT NULL,
  `available_seats` integer UNSIGNED NOT NULL CHECK (`available_seats` >= 0),
  `total_seats` integer UNSIGNED NOT NULL CHECK (`total_seats` >= 0),
  `fare_per_seat` integer UNSIGNED NOT NULL CHECK (`fare_per_seat` >= 0),
  `solo_cab_fare` integer UNSIGNED NOT NULL CHECK (`solo_cab_fare` >= 0),
  `gender_preference` varchar(20) NOT NULL,
  `is_ev` bool NOT NULL,
  `is_recurring` bool NOT NULL,
  `recurring_days` varchar(60) NOT NULL,
  `spare_helmet_ready` bool NOT NULL,
  `status` varchar(20) NOT NULL,
  `map_x` integer UNSIGNED NOT NULL CHECK (`map_x` >= 0),
  `map_y` integer UNSIGNED NOT NULL CHECK (`map_y` >= 0),
  `created_at` datetime(6) NOT NULL,
  `host_id` bigint NOT NULL,
  `vehicle_id` bigint NULL,
  CONSTRAINT `rides_ridepool_host_id_9b259b21_fk_accounts_studentuser_id`
    FOREIGN KEY (`host_id`) REFERENCES `accounts_studentuser` (`id`),
  CONSTRAINT `rides_ridepool_vehicle_id_0bc5e850_fk_rides_vehicle_id`
    FOREIGN KEY (`vehicle_id`) REFERENCES `rides_vehicle` (`id`)
);

CREATE TABLE `rides_ridebooking` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `pickup_point` varchar(160) NOT NULL,
  `drop_point` varchar(160) NOT NULL,
  `detour_meters` integer UNSIGNED NOT NULL CHECK (`detour_meters` >= 0),
  `boarding_pin` varchar(4) NOT NULL,
  `carries_own_helmet` bool NOT NULL,
  `status` varchar(20) NOT NULL,
  `fare_amount` integer UNSIGNED NOT NULL CHECK (`fare_amount` >= 0),
  `co2_saved_kg` numeric(5, 2) NOT NULL,
  `booked_at` datetime(6) NOT NULL,
  `completed_at` datetime(6) NULL,
  `rider_id` bigint NOT NULL,
  `pool_id` bigint NOT NULL,
  CONSTRAINT `rides_ridebooking_rider_id_2af99a62_fk_accounts_studentuser_id`
    FOREIGN KEY (`rider_id`) REFERENCES `accounts_studentuser` (`id`),
  CONSTRAINT `rides_ridebooking_pool_id_34d94e44_fk_rides_ridepool_id`
    FOREIGN KEY (`pool_id`) REFERENCES `rides_ridepool` (`id`)
);

CREATE TABLE `rides_ridefeedback` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `rating` smallint UNSIGNED NOT NULL CHECK (`rating` >= 0),
  `tags` varchar(160) NOT NULL,
  `comment` longtext NOT NULL,
  `created_at` datetime(6) NOT NULL,
  `booking_id` bigint NOT NULL,
  `reviewee_id` bigint NOT NULL,
  `reviewer_id` bigint NOT NULL,
  CONSTRAINT `rides_ridefeedback_booking_id_reviewer_id_dd629869_uniq`
    UNIQUE (`booking_id`, `reviewer_id`),
  CONSTRAINT `rides_ridefeedback_booking_id_c3086c04_fk_rides_ridebooking_id`
    FOREIGN KEY (`booking_id`) REFERENCES `rides_ridebooking` (`id`),
  CONSTRAINT `rides_ridefeedback_reviewee_id_20ee2164_fk_accounts_`
    FOREIGN KEY (`reviewee_id`) REFERENCES `accounts_studentuser` (`id`),
  CONSTRAINT `rides_ridefeedback_reviewer_id_b6614d06_fk_accounts_`
    FOREIGN KEY (`reviewer_id`) REFERENCES `accounts_studentuser` (`id`)
);

-- 1.3 Wallet, Campus Pass & Transaction Ledger (wallet app)
CREATE TABLE `wallet_walletaccount` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `balance` integer NOT NULL,
  `host_earnings_total` integer NOT NULL,
  `total_saved_vs_cab` integer NOT NULL,
  `upi_autopay_enabled` bool NOT NULL,
  `updated_at` datetime(6) NOT NULL,
  `user_id` bigint NOT NULL UNIQUE,
  CONSTRAINT `wallet_walletaccount_user_id_e1406b77_fk_accounts_studentuser_id`
    FOREIGN KEY (`user_id`) REFERENCES `accounts_studentuser` (`id`)
);

CREATE TABLE `wallet_campuspass` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `plan_name` varchar(100) NOT NULL,
  `price` integer UNSIGNED NOT NULL CHECK (`price` >= 0),
  `total_rides` integer UNSIGNED NOT NULL CHECK (`total_rides` >= 0),
  `rides_remaining` integer UNSIGNED NOT NULL CHECK (`rides_remaining` >= 0),
  `is_active` bool NOT NULL,
  `purchased_at` datetime(6) NOT NULL,
  `user_id` bigint NOT NULL,
  CONSTRAINT `wallet_campuspass_user_id_fe2375e3_fk_accounts_studentuser_id`
    FOREIGN KEY (`user_id`) REFERENCES `accounts_studentuser` (`id`)
);

CREATE TABLE `wallet_wallettransaction` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `tx_type` varchar(20) NOT NULL,
  `title` varchar(160) NOT NULL,
  `subtitle` varchar(160) NOT NULL,
  `method` varchar(40) NOT NULL,
  `amount` integer NOT NULL,
  `balance_after` integer NOT NULL,
  `created_at` datetime(6) NOT NULL,
  `wallet_id` bigint NOT NULL,
  CONSTRAINT `wallet_wallettransac_wallet_id_b438357c_fk_wallet_wa`
    FOREIGN KEY (`wallet_id`) REFERENCES `wallet_walletaccount` (`id`)
);

-- 1.4 Notifications & Admin Complaint Reports (notifications app)
CREATE TABLE `notifications_notification` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `category` varchar(20) NOT NULL,
  `title` varchar(120) NOT NULL,
  `message` longtext NOT NULL,
  `link_url` varchar(200) NOT NULL,
  `is_read` bool NOT NULL,
  `created_at` datetime(6) NOT NULL,
  `user_id` bigint NOT NULL,
  CONSTRAINT `notifications_notifi_user_id_b5e8c0ff_fk_accounts_`
    FOREIGN KEY (`user_id`) REFERENCES `accounts_studentuser` (`id`)
);

CREATE TABLE `notifications_complaintreport` (
  `id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY,
  `category` varchar(30) NOT NULL,
  `description` longtext NOT NULL,
  `status` varchar(20) NOT NULL,
  `admin_notes` longtext NOT NULL,
  `created_at` datetime(6) NOT NULL,
  `updated_at` datetime(6) NOT NULL,
  `booking_id` bigint NULL,
  `reported_user_id` bigint NULL,
  `reporter_id` bigint NOT NULL,
  CONSTRAINT `notifications_compla_booking_id_f3f4f750_fk_rides_rid`
    FOREIGN KEY (`booking_id`) REFERENCES `rides_ridebooking` (`id`),
  CONSTRAINT `notifications_compla_reported_user_id_2270177c_fk_accounts_`
    FOREIGN KEY (`reported_user_id`) REFERENCES `accounts_studentuser` (`id`),
  CONSTRAINT `notifications_compla_reporter_id_742a0c08_fk_accounts_`
    FOREIGN KEY (`reporter_id`) REFERENCES `accounts_studentuser` (`id`)
);


-- -----------------------------------------------------------------------------
-- 2. CORE READ & JOIN QUERIES (DQL — Student App & Explore Filters)
-- -----------------------------------------------------------------------------

-- 2.1 Explore Rides: Active pools with host profile & vehicle details
SELECT p.id, p.origin, p.destination, p.corridor_via, p.fare_per_seat,
       p.available_seats, p.gender_preference, p.is_ev,
       u.first_name, u.last_name, u.rating_avg,
       v.make_model, v.plate_number
FROM rides_ridepool p
INNER JOIN accounts_studentuser u ON p.host_id = u.id
LEFT OUTER JOIN rides_vehicle v ON p.vehicle_id = v.id
WHERE p.status = 'active'
  AND (p.origin LIKE '%FC Road%' OR p.corridor_via LIKE '%Baner%')
ORDER BY p.created_at DESC;

-- 2.2 My Commutes: Confirmed bookings joining pool, host, and rider
SELECT b.id, b.boarding_pin, b.pickup_point, b.drop_point, b.status,
       b.fare_amount, p.origin, p.destination,
       host.first_name AS host_name, rider.first_name AS rider_name
FROM rides_ridebooking b
INNER JOIN rides_ridepool p ON b.pool_id = p.id
INNER JOIN accounts_studentuser host ON p.host_id = host.id
INNER JOIN accounts_studentuser rider ON b.rider_id = rider.id
WHERE b.status = 'confirmed'
ORDER BY b.booked_at DESC;

-- 2.3 Wallet Transaction Ledger (latest 5 entries per student)
SELECT t.tx_type, t.title, t.method, t.amount, t.balance_after, t.created_at,
       u.username, w.balance
FROM wallet_wallettransaction t
INNER JOIN wallet_walletaccount w ON t.wallet_id = w.id
INNER JOIN accounts_studentuser u ON w.user_id = u.id
ORDER BY t.created_at DESC
LIMIT 5;

-- 2.4 Unread Notifications Feed
SELECT id, category, title, message, link_url, created_at
FROM notifications_notification
WHERE is_read = 0
ORDER BY created_at DESC
LIMIT 5;


-- -----------------------------------------------------------------------------
-- 3. ATOMIC TRANSACTION: JOIN RIDE POOL + BOARDING PIN + WALLET SETTLEMENT
-- -----------------------------------------------------------------------------

START TRANSACTION;

-- Lock pool row to prevent race-condition double booking on last seat
SELECT * FROM rides_ridepool WHERE id = 1 FOR UPDATE;

-- Check for duplicate active booking & usable Campus Pass
SELECT * FROM rides_ridebooking
WHERE pool_id = 1 AND rider_id = 5 AND status IN ('requested', 'confirmed')
LIMIT 1;

SELECT * FROM wallet_campuspass
WHERE user_id = 5 AND is_active = 1 AND rides_remaining > 0
ORDER BY purchased_at DESC LIMIT 1;

-- Debit passenger wallet & record pool split ledger entry
UPDATE wallet_walletaccount
SET balance = balance - 42,
    total_saved_vs_cab = total_saved_vs_cab + 123,
    updated_at = NOW()
WHERE user_id = 5;

INSERT INTO wallet_wallettransaction
  (wallet_id, tx_type, title, subtitle, method, amount, balance_after, created_at)
VALUES
  (5, 'ride_debit', 'Pool split · FC Road -> Hinjawadi', '25 Dec · Aarav M.', 'Wallet', -42, 598, NOW());

-- Credit Ride Host wallet & record host offset payout
UPDATE wallet_walletaccount
SET balance = balance + 42,
    host_earnings_total = host_earnings_total + 42,
    updated_at = NOW()
WHERE user_id = 1;

INSERT INTO wallet_wallettransaction
  (wallet_id, tx_type, title, subtitle, method, amount, balance_after, created_at)
VALUES
  (1, 'host_credit', 'Ride Host offset · Vikram D.', '25 Dec · FC Road', 'Host payout', 42, 682, NOW());

-- Create confirmed booking with 4-digit boarding PIN & decrement seat count
INSERT INTO rides_ridebooking
  (pool_id, rider_id, pickup_point, drop_point, detour_meters, boarding_pin,
   carries_own_helmet, status, fare_amount, co2_saved_kg, booked_at)
VALUES
  (1, 5, 'FC Road, Shivajinagar', 'Hinjawadi Phase 1', 150, '4829',
   1, 'confirmed', 42, 0.89, NOW());

UPDATE rides_ridepool
SET available_seats = available_seats - 1
WHERE id = 1;

COMMIT;


-- -----------------------------------------------------------------------------
-- 4. WALLET TOP-UP & CAMPUS PASS PURCHASE TRANSACTIONS (wallet/views.py)
-- -----------------------------------------------------------------------------

-- 4.1 UPI Wallet Top-up
START TRANSACTION;
SELECT * FROM wallet_walletaccount WHERE user_id = 5 FOR UPDATE;
UPDATE wallet_walletaccount SET balance = balance + 500, updated_at = NOW() WHERE user_id = 5;
INSERT INTO wallet_wallettransaction
  (wallet_id, tx_type, title, subtitle, method, amount, balance_after, created_at)
VALUES
  (5, 'topup', 'UPI Wallet Top-up', '25 Dec · UPI · GPay', 'UPI', 500, 1098, NOW());
COMMIT;

-- 4.2 Weekly Campus Pass Purchase (Rs 199 for 10 rides)
START TRANSACTION;
SELECT * FROM wallet_walletaccount WHERE user_id = 5 FOR UPDATE;
UPDATE wallet_walletaccount SET balance = balance - 199, updated_at = NOW() WHERE user_id = 5;
UPDATE wallet_campuspass SET is_active = 0 WHERE user_id = 5 AND is_active = 1;
INSERT INTO wallet_campuspass
  (user_id, plan_name, price, total_rides, rides_remaining, is_active, purchased_at)
VALUES
  (5, 'Weekly Student Bundle', 199, 10, 10, 1, NOW());
COMMIT;


-- -----------------------------------------------------------------------------
-- 5. RIDE COMPLETION, RATING & CO2 AGGREGATIONS (rides/views.py)
-- -----------------------------------------------------------------------------

-- Complete ride & increment CO2 savings + green commute streak
UPDATE rides_ridebooking SET status = 'completed', completed_at = NOW() WHERE id = 1;
UPDATE accounts_studentuser
SET total_pools = total_pools + 1,
    green_streak_days = green_streak_days + 1,
    co2_saved_kg = co2_saved_kg + 0.89
WHERE id IN (1, 5);

-- Upsert post-ride rating (enforces UNIQUE(booking_id, reviewer_id))
INSERT INTO rides_ridefeedback (booking_id, reviewer_id, reviewee_id, rating, tags, comment, created_at)
VALUES (1, 5, 1, 5, 'Punctual, Safe Ride', 'Smooth ride with spare helmet.', NOW())
ON DUPLICATE KEY UPDATE rating = VALUES(rating), tags = VALUES(tags), comment = VALUES(comment);

-- Recalculate host average rating
SELECT AVG(rating) AS avg_rating FROM rides_ridefeedback WHERE reviewee_id = 1;


-- -----------------------------------------------------------------------------
-- 6. ADMIN CONSOLE VERIFICATION, COMPLAINTS & KPI QUERIES (notifications/views.py)
-- -----------------------------------------------------------------------------

-- Pending student KYC queue
SELECT id, username, first_name, last_name, campus, student_id_number, verification_status
FROM accounts_studentuser
WHERE is_staff = 0 AND verification_status = 'pending'
ORDER BY date_joined DESC;

-- Pending vehicle RC & DL queue
SELECT v.id, v.make_model, v.plate_number, v.license_number, v.verification_status,
       u.first_name, u.last_name
FROM rides_vehicle v
INNER JOIN accounts_studentuser u ON v.owner_id = u.id
WHERE v.verification_status = 'pending'
ORDER BY v.updated_at DESC;

-- Open / investigating complaints with reporter, reported user, and ride context
SELECT c.id, c.category, c.description, c.status,
       rep.username AS reporter, ruser.username AS reported_user,
       p.origin, p.destination
FROM notifications_complaintreport c
INNER JOIN accounts_studentuser rep ON c.reporter_id = rep.id
LEFT OUTER JOIN accounts_studentuser ruser ON c.reported_user_id = ruser.id
LEFT OUTER JOIN rides_ridebooking b ON c.booking_id = b.id
LEFT OUTER JOIN rides_ridepool p ON b.pool_id = p.id
WHERE c.status IN ('open', 'investigating')
ORDER BY c.created_at DESC;

-- Approve student / verify vehicle / resolve complaint
UPDATE accounts_studentuser SET verification_status = 'verified' WHERE id = 2;
UPDATE rides_vehicle SET verification_status = 'verified' WHERE id = 3;
UPDATE notifications_complaintreport
SET status = 'resolved', admin_notes = 'Verified and warning issued', updated_at = NOW()
WHERE id = 1;

-- Admin KPI aggregates
SELECT SUM(co2_saved_kg) AS total_co2_kg FROM accounts_studentuser;
SELECT COUNT(*) AS active_pools FROM rides_ridepool WHERE status = 'active';
SELECT COUNT(*) AS completed_rides FROM rides_ridebooking WHERE status = 'completed';
SELECT SUM(amount) AS net_wallet_volume FROM wallet_wallettransaction;
