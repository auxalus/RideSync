import os
from datetime import date, timedelta
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import StudentUser
from notifications.models import ComplaintReport, Notification
from rides.models import RideBooking, RideFeedback, RidePool, Vehicle
from wallet.models import CampusPass, WalletAccount, WalletTransaction


class Command(BaseCommand):
    help = "Seed RideSync MySQL database with realistic Pune campus commute data."

    def handle(self, *args, **options):
        now = timezone.now()

        def ensure_user(username, defaults, password="ridepool2026"):
            user, created = StudentUser.objects.get_or_create(username=username, defaults=defaults)
            if created:
                user.set_password(password)
                user.save()
            return user

        admin_user = ensure_user(
            "campus_admin",
            {
                "email": "admin@ridesync.edu.in",
                "first_name": "Ekta",
                "last_name": "Admin",
                "phone": "+91 20 2565 1100",
                "gender": "prefer_not",
                "campus": "IMCC, Pune",
                "student_id_number": "IMCC-ADMIN-01",
                "college_email_verified": True,
                "mobile_verified": True,
                "verification_status": "verified",
                "is_staff": True,
                "is_superuser": False,
            },
            password="admin2026",
        )
        if admin_user.is_superuser:
            admin_user.is_superuser = False
            admin_user.save(update_fields=["is_superuser"])
        WalletAccount.objects.get_or_create(user=admin_user, defaults={"balance": 0})

        superadmin_email = os.getenv("RIDESYNC_SUPERADMIN_EMAIL", "").strip().lower()
        superadmin_password = os.getenv("RIDESYNC_SUPERADMIN_PASSWORD", "")
        if superadmin_email and superadmin_password:
            superadmin_username = os.getenv("RIDESYNC_SUPERADMIN_USERNAME", "superadmin").strip()
            superadmin_user, sa_created = StudentUser.objects.get_or_create(
                username=superadmin_username,
                defaults={
                    "email": superadmin_email,
                    "first_name": "RideSync",
                    "last_name": "Superadmin",
                    "campus": "IMCC, Pune",
                    "college_email_verified": True,
                    "mobile_verified": True,
                    "verification_status": "verified",
                    "is_staff": True,
                    "is_superuser": True,
                },
            )
            if sa_created:
                superadmin_user.set_password(superadmin_password)
                superadmin_user.save()
            WalletAccount.objects.get_or_create(user=superadmin_user, defaults={"balance": 0})

        aarav = ensure_user(
            "aarav",
            {
                "email": "aarav.mehta@imcc.edu.in",
                "first_name": "Aarav",
                "last_name": "Mehta",
                "phone": "+91 98450 21890",
                "gender": "male",
                "campus": "IMCC, Pune",
                "student_id_number": "IMCC-MCA-2026-001",
                "college_email_verified": True,
                "mobile_verified": True,
                "verification_status": "verified",
                "preferred_role": "rider",
                "rating_avg": Decimal("4.92"),
                "total_pools": 64,
                "green_streak_days": 5,
                "co2_saved_kg": Decimal("18.40"),
                "sos_contact_name": "IMCC Campus Security",
                "sos_contact_phone": "+91 20 2565 1100",
                "is_staff": False,
                "is_superuser": False,
            },
        )
        if aarav.is_staff:
            aarav.is_staff = False
            aarav.is_superuser = False
            aarav.save(update_fields=["is_staff", "is_superuser"])

        rohan = ensure_user(
            "rohan",
            {
                "email": "rohan.kulkarni@coep.ac.in",
                "first_name": "Rohan",
                "last_name": "Kulkarni",
                "phone": "+91 98230 11223",
                "gender": "male",
                "campus": "COEP Pune",
                "student_id_number": "COEP-2026-114",
                "college_email_verified": True,
                "mobile_verified": True,
                "verification_status": "verified",
                "rating_avg": Decimal("4.95"),
                "total_pools": 48,
                "green_streak_days": 7,
                "co2_saved_kg": Decimal("24.10"),
            },
        )

        neha = ensure_user(
            "neha",
            {
                "email": "neha.joshi@imcc.edu.in",
                "first_name": "Neha",
                "last_name": "Joshi",
                "phone": "+91 97650 33445",
                "gender": "female",
                "campus": "IMCC, Pune",
                "student_id_number": "IMCC-MCA-2026-019",
                "college_email_verified": True,
                "mobile_verified": True,
                "verification_status": "verified",
                "rating_avg": Decimal("4.94"),
                "total_pools": 39,
                "green_streak_days": 6,
                "co2_saved_kg": Decimal("16.80"),
            },
        )

        siddharth = ensure_user(
            "siddharth",
            {
                "email": "siddharth.rao@mitwpu.edu.in",
                "first_name": "Siddharth",
                "last_name": "Rao",
                "phone": "+91 98111 55667",
                "gender": "male",
                "campus": "MIT-WPU, Pune",
                "student_id_number": "MIT-2026-082",
                "college_email_verified": True,
                "mobile_verified": True,
                "verification_status": "verified",
                "rating_avg": Decimal("4.89"),
                "total_pools": 29,
                "green_streak_days": 4,
                "co2_saved_kg": Decimal("14.20"),
            },
        )

        vikram = ensure_user(
            "vikram",
            {
                "email": "vikram.deshmukh@vit.edu",
                "first_name": "Vikram",
                "last_name": "Deshmukh",
                "phone": "+91 98901 77889",
                "gender": "male",
                "campus": "VIT Pune",
                "student_id_number": "VIT-2026-205",
                "college_email_verified": True,
                "mobile_verified": True,
                "verification_status": "verified",
                "rating_avg": Decimal("4.95"),
                "total_pools": 22,
                "green_streak_days": 3,
                "co2_saved_kg": Decimal("9.60"),
            },
        )

        priya = ensure_user(
            "priya",
            {
                "email": "priya.sharma@imcc.edu.in",
                "first_name": "Priya",
                "last_name": "Sharma",
                "phone": "+91 97300 44112",
                "gender": "female",
                "campus": "IMCC, Pune",
                "student_id_number": "IMCC-MCA-2026-042",
                "college_email_verified": True,
                "mobile_verified": True,
                "verification_status": "pending",
                "rating_avg": Decimal("4.88"),
                "total_pools": 3,
                "green_streak_days": 1,
                "co2_saved_kg": Decimal("2.40"),
            },
        )

        # Seed Wallets
        aarav_wallet, w_created = WalletAccount.objects.get_or_create(
            user=aarav,
            defaults={
                "balance": 640,
                "host_earnings_total": 1280,
                "total_saved_vs_cab": 2940,
                "upi_autopay_enabled": True,
            },
        )
        if w_created:
            WalletTransaction.objects.bulk_create(
                [
                    WalletTransaction(
                        wallet=aarav_wallet,
                        tx_type="ride_debit",
                        title="Pool split · FC Road → Hinjawadi",
                        subtitle="19 Dec · Rohan K.",
                        method="Wallet",
                        amount=-42,
                        balance_after=640,
                    ),
                    WalletTransaction(
                        wallet=aarav_wallet,
                        tx_type="host_credit",
                        title="Ride Host offset · Vikram D.",
                        subtitle="18 Dec · Wakad Bridge",
                        method="Host payout",
                        amount=45,
                        balance_after=682,
                    ),
                    WalletTransaction(
                        wallet=aarav_wallet,
                        tx_type="topup",
                        title="UPI Wallet Top-up",
                        subtitle="16 Dec · GPay",
                        method="UPI",
                        amount=500,
                        balance_after=637,
                    ),
                ]
            )

        for other in [rohan, neha, siddharth, vikram, priya]:
            WalletAccount.objects.get_or_create(
                user=other,
                defaults={"balance": 450, "host_earnings_total": 520, "total_saved_vs_cab": 1100},
            )

        CampusPass.objects.get_or_create(
            user=aarav,
            plan_name="Weekly Student Bundle",
            defaults={"price": 199, "total_rides": 10, "rides_remaining": 6, "is_active": True},
        )

        # Seed Vehicles
        v_aarav, _ = Vehicle.objects.get_or_create(
            owner=aarav,
            plate_number="MH-12-MN-4821",
            defaults={
                "make_model": "Honda Activa 6G",
                "vehicle_type": "Scooter (Petrol)",
                "license_number": "MH12 20210048291",
                "license_expiry": date(2031, 8, 14),
                "spare_helmet_verified": True,
                "hairnet_stocked": True,
                "verification_status": "verified",
                "is_primary": True,
            },
        )
        v_rohan, _ = Vehicle.objects.get_or_create(
            owner=rohan,
            plate_number="MH-12-EV-9012",
            defaults={
                "make_model": "Ather 450X",
                "vehicle_type": "Electric Scooter (EV)",
                "license_number": "MH12 20200019283",
                "license_expiry": date(2030, 11, 20),
                "spare_helmet_verified": True,
                "verification_status": "verified",
                "is_primary": True,
            },
        )
        v_neha, _ = Vehicle.objects.get_or_create(
            owner=neha,
            plate_number="MH-12-MN-3314",
            defaults={
                "make_model": "Honda Activa 6G",
                "vehicle_type": "Scooter (Petrol)",
                "license_number": "MH12 20220077412",
                "license_expiry": date(2032, 4, 10),
                "spare_helmet_verified": True,
                "verification_status": "verified",
                "is_primary": True,
            },
        )
        v_siddharth, _ = Vehicle.objects.get_or_create(
            owner=siddharth,
            plate_number="MH-12-EV-5108",
            defaults={
                "make_model": "TVS iQube",
                "vehicle_type": "Electric Scooter (EV)",
                "license_number": "MH12 20210066310",
                "license_expiry": date(2031, 9, 18),
                "spare_helmet_verified": True,
                "verification_status": "verified",
                "is_primary": True,
            },
        )
        Vehicle.objects.get_or_create(
            owner=priya,
            plate_number="MH-14-AB-2290",
            defaults={
                "make_model": "Suzuki Access 125",
                "vehicle_type": "Scooter (Petrol)",
                "license_number": "MH14 20230011204",
                "license_expiry": date(2033, 2, 15),
                "spare_helmet_verified": True,
                "verification_status": "pending",
                "is_primary": True,
            },
        )

        # Seed RidePools
        p_rohan, _ = RidePool.objects.get_or_create(
            host=rohan,
            origin="FC Road, Shivajinagar",
            destination="Hinjawadi Phase 1",
            defaults={
                "vehicle": v_rohan,
                "corridor_via": "Ganeshkhind & Baner Rd",
                "departure_time": now + timedelta(minutes=15),
                "pickup_eta_minutes": 3,
                "trip_duration_minutes": 22,
                "distance_km": Decimal("12.4"),
                "available_seats": 1,
                "total_seats": 1,
                "fare_per_seat": 42,
                "solo_cab_fare": 165,
                "gender_preference": "any",
                "is_ev": True,
                "is_recurring": True,
                "recurring_days": "Mon–Fri",
                "spare_helmet_ready": True,
                "status": "active",
                "map_x": 482,
                "map_y": 192,
            },
        )
        p_neha, _ = RidePool.objects.get_or_create(
            host=neha,
            origin="FC Road, Shivajinagar",
            destination="Hinjawadi Phase 1",
            defaults={
                "vehicle": v_neha,
                "corridor_via": "University Chowk & Baner Rd",
                "departure_time": now + timedelta(days=1, hours=2),
                "pickup_eta_minutes": 5,
                "trip_duration_minutes": 24,
                "distance_km": Decimal("12.4"),
                "available_seats": 1,
                "total_seats": 1,
                "fare_per_seat": 38,
                "solo_cab_fare": 165,
                "gender_preference": "women_only",
                "is_ev": False,
                "is_recurring": True,
                "recurring_days": "Mon, Wed, Fri",
                "spare_helmet_ready": True,
                "status": "active",
                "map_x": 336,
                "map_y": 136,
            },
        )
        p_siddharth, _ = RidePool.objects.get_or_create(
            host=siddharth,
            origin="FC Road, Shivajinagar",
            destination="Hinjawadi Phase 1",
            defaults={
                "vehicle": v_siddharth,
                "corridor_via": "Aundh & Wakad Bridge",
                "departure_time": now + timedelta(days=2, hours=5),
                "pickup_eta_minutes": 4,
                "trip_duration_minutes": 23,
                "distance_km": Decimal("12.4"),
                "available_seats": 1,
                "total_seats": 1,
                "fare_per_seat": 36,
                "solo_cab_fare": 165,
                "gender_preference": "men_only",
                "is_ev": True,
                "is_recurring": False,
                "spare_helmet_ready": True,
                "status": "active",
                "map_x": 195,
                "map_y": 88,
            },
        )
        p_aarav, _ = RidePool.objects.get_or_create(
            host=aarav,
            origin="FC Road, Shivajinagar",
            destination="Hinjawadi Phase 1",
            defaults={
                "vehicle": v_aarav,
                "corridor_via": "University Chowk & Wakad",
                "departure_time": now + timedelta(minutes=20),
                "pickup_eta_minutes": 4,
                "trip_duration_minutes": 22,
                "distance_km": Decimal("12.4"),
                "available_seats": 1,
                "total_seats": 1,
                "fare_per_seat": 45,
                "solo_cab_fare": 165,
                "gender_preference": "any",
                "is_ev": False,
                "is_recurring": True,
                "recurring_days": "Mon–Fri",
                "spare_helmet_ready": True,
                "status": "active",
                "map_x": 420,
                "map_y": 165,
            },
        )

        # Seed RideBookings if none exist yet for Aarav
        if not RideBooking.objects.exists():
            # Incoming pillion request on Aarav's hosted pool
            RideBooking.objects.create(
                pool=p_aarav,
                rider=vikram,
                pickup_point="University Chowk",
                drop_point="Wakad Bridge",
                detour_meters=200,
                boarding_pin="3108",
                carries_own_helmet=True,
                status="requested",
                fare_amount=45,
                co2_saved_kg=Decimal("0.78"),
            )
            # Active boarding pass for Aarav with Rohan
            RideBooking.objects.create(
                pool=p_rohan,
                rider=aarav,
                pickup_point="FC Road, Shivajinagar",
                drop_point="Hinjawadi Phase 1",
                detour_meters=120,
                boarding_pin="4821",
                carries_own_helmet=False,
                status="confirmed",
                fare_amount=42,
                co2_saved_kg=Decimal("0.92"),
            )
            # Completed ride history rows
            b_hist1 = RideBooking.objects.create(
                pool=p_rohan,
                rider=aarav,
                pickup_point="FC Road, Shivajinagar",
                drop_point="Hinjawadi Ph 1",
                boarding_pin="4419",
                status="completed",
                fare_amount=42,
                co2_saved_kg=Decimal("0.92"),
                completed_at=now - timedelta(days=1),
            )
            b_hist2 = RideBooking.objects.create(
                pool=p_aarav,
                rider=vikram,
                pickup_point="Wakad Bridge",
                drop_point="University Chowk",
                boarding_pin="2091",
                status="completed",
                fare_amount=45,
                co2_saved_kg=Decimal("0.78"),
                completed_at=now - timedelta(days=2),
            )
            RideBooking.objects.create(
                pool=p_neha,
                rider=aarav,
                pickup_point="Kothrud IMCC",
                drop_point="Baner Rd",
                boarding_pin="7782",
                status="completed",
                fare_amount=38,
                co2_saved_kg=Decimal("0.65"),
                completed_at=now - timedelta(days=3),
            )

            # Seed sample feedback
            RideFeedback.objects.create(
                booking=b_hist2,
                reviewer=vikram,
                reviewee=aarav,
                rating=5,
                tags="Helmet Verified, Punctual",
                comment="Smooth morning commute via University Chowk. Spare ISI helmet was spotless.",
            )
            RideFeedback.objects.create(
                booking=b_hist1,
                reviewer=aarav,
                reviewee=rohan,
                rating=5,
                tags="Smooth EV Ride, Safe Speed",
                comment="Zero-vibration ride on the Ather 450X, reached Hinjawadi right before 9 AM lab.",
            )

        # Seed Notifications
        if not Notification.objects.filter(user=aarav).exists():
            Notification.objects.bulk_create(
                [
                    Notification(
                        user=aarav,
                        category="booking",
                        title="Incoming pillion request",
                        message="Vikram Deshmukh (4.95 ★) requested pickup at University Chowk (+₹45).",
                        link_url="/dashboard/",
                    ),
                    Notification(
                        user=aarav,
                        category="booking",
                        title="Boarding PIN 4821 active",
                        message="Rohan Kulkarni (Ather 450X) arrives in 3 min at FC Road, Shivajinagar.",
                        link_url="/commutes/",
                    ),
                    Notification(
                        user=aarav,
                        category="alert",
                        title="5-day green commute streak!",
                        message="You have saved 18.4 kg CO2 across 24 pooled rides this month.",
                        link_url="/wallet/",
                    ),
                ]
            )

        # Seed sample ComplaintReport for Admin console
        if not ComplaintReport.objects.exists():
            ComplaintReport.objects.create(
                reporter=neha,
                reported_user=priya,
                category="verification",
                description="Student requested pool hosting before RC document review was finalized.",
                status="open",
                admin_notes="Pending vehicle RC verification in Admin Console.",
            )

        self.stdout.write(self.style.SUCCESS("RideSync MySQL database seeded successfully."))
